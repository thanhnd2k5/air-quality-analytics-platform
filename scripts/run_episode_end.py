#!/usr/bin/env python3
"""H3b (plan v3 §5b): expected hours until a PM2.5 episode ends.

Stages (each reads what the previous one wrote):

  fit       build the hourly panel (H1 causal PM2.5 + UCI weather), count episodes, build
            the rows; fit Kaplan–Meier (train), the discrete-time HistGB and, when
            scikit-survival is installed, a Random Survival Forest; score validation,
            choose the main model by MODEL_RULE, grouped permutation importance on val.
            Writes models/pm25_episode_end_v3/ and the val artifacts. Test is not read.
  evaluate  score the test half-year once (station episodes and city-wide episodes,
            episode bootstrap), per-hour reasons for test rows, predictions parquet,
            figures, decision_note.md.
  load      TRUNCATE + COPY staging.episode_end_v3_raw (test station-hours ≥ 115).

    python scripts/run_episode_end.py --stage fit
    python scripts/run_episode_end.py --stage evaluate
    python scripts/run_episode_end.py --stage load
    python scripts/run_episode_end.py                # fit + evaluate (no database)

Outputs: artifacts/classification_v3/episode_end/, models/pm25_episode_end_v3/.
Cache (gitignored): data/temp/episode_end_rows_cache.parquet.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "4")

import joblib  # noqa: E402
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

import src.classification.episode_end as ee  # noqa: E402
from src.classification.importance import grouped_permutation_importance, importance_shares  # noqa: E402
from src.clustering.window_profiles import episode_runs  # noqa: E402

OUT = ROOT / "artifacts" / "classification_v3" / "episode_end"
FIG = OUT / "figures"
MODEL_DIR = ROOT / "models" / "pm25_episode_end_v3"
BUNDLE = MODEL_DIR / "bundle.joblib"
CACHE = ROOT / "data" / "temp" / "episode_end_rows_cache.parquet"
PRED_PATH = OUT / "predictions.parquet"
STATIONS = ROOT / "data" / "raw" / "reference" / "stations.csv"
PERMUTATION_REPEATS = 5
PERMUTATION_SEED = 42

INK = "#191919"
INK_2 = "#666666"
GRID = "#e6e6e6"
SERIES = ("#257de0", "#f47230")

MODEL_LABEL = {
    "histgb": "HistGB thời gian rời rạc",
    "rsf": "Random Survival Forest",
    "km": "Kaplan–Meier theo số giờ đã kéo dài và mùa",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _log(msg: str, t0: float) -> None:
    line = f"[{time.time() - t0:7.1f}s] {msg}"
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(line.encode(enc, errors="replace").decode(enc), flush=True)


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if not np.isfinite(f) else f
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, (pd.Timestamp, datetime)):
        return str(v)
    return v


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(_jsonable(payload), indent=2, ensure_ascii=False), encoding="utf-8")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
def build_data(t0: float) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(rows with features, station episodes, city episodes, ≥115 test hours for the warehouse)."""
    _log("load panel (H1 causal PM2.5 + UCI weather)", t0)
    panel = ee.load_panel(ROOT)
    _log("episode_catalog (H1 causal series)", t0)
    episodes = ee.station_episodes(panel)
    episodes["split"] = ee.split_of(episodes["start_time"]).to_numpy()
    city = ee.city_episodes(panel)
    city["split"] = ee.split_of(city["start_time"]).to_numpy()
    _log(f"{len(episodes)} station episodes, {len(city)} city episodes; features", t0)
    feats = ee.build_features(panel, pd.read_csv(STATIONS))
    rows = ee.episode_rows(episodes)
    keep_cols = [
        "station_key", "station_name", "event_time_local", "pm25_observed", "substituted", "run_hours",
        *[c for c in ee.FEATURE_COLS if c not in ("hours_so_far", "station_key")],
    ]
    rows = rows.merge(feats.loc[:, keep_cols], on=["station_key", "event_time_local"], how="left", validate="one_to_one")
    if not (rows["run_hours"] == rows["hours_so_far"]).all():
        raise AssertionError("run_hours (≤ t) disagrees with the catalog's hours_so_far")
    rows["city_episode_id"] = ee.attach_city_episode(rows, city).to_numpy()
    # Test station-hours ≥ 115 that are not rows yet (run shorter than 3 h at t): warehouse only.
    split = ee.split_of(feats["event_time_local"])
    short = feats.loc[split.eq("test").fillna(False).to_numpy(dtype=bool) & (feats["run_hours"].between(1, ee.MIN_HOURS - 1)).to_numpy(),
                      ["station_key", "station_name", "event_time_local", "pm25_ug_m3", "pm25_observed", "substituted", "run_hours"]]
    # Raw-series counts, for the decision note only.
    raw = panel.assign(pm25_ug_m3=panel["pm25_observed"])
    raw_eps = episode_runs(raw.loc[:, ["station_key", "event_time_local", "pm25_ug_m3"]])
    raw_eps["split"] = ee.split_of(raw_eps["start_time"]).to_numpy()
    raw_city = ee.city_episodes(raw)
    raw_city["split"] = ee.split_of(raw_city["start_time"]).to_numpy()
    counts = []
    for split_name in ("train", "val", "test"):
        e = episodes.loc[episodes["split"] == split_name]
        r = rows.loc[rows["split"] == split_name]
        counts.append(
            {
                "split": split_name,
                "station_episodes": len(e),
                "station_episodes_raw_series": int((raw_eps["split"] == split_name).sum()),
                "station_duration_median_h": float(e["duration_hours"].median()),
                "station_duration_max_h": int(e["duration_hours"].max()),
                "station_episodes_cut_by_missing_hour": int((~e["ended_observed"]).sum()),
                "city_episodes": int((city["split"] == split_name).sum()),
                "city_episodes_raw_series": int((raw_city["split"] == split_name).sum()),
                "rows": len(r),
                "rows_end_observed": int(r["event"].sum()),
                "rows_censored_missing": int((r["censor_reason"] == "missing").sum()),
                "rows_censored_split_end": int((r["censor_reason"] == "split_end").sum()),
                "rows_in_city_episodes": int(r["city_episode_id"].notna().sum()),
                "episodes_with_rows": int(r["episode_id"].nunique()),
                "episodes_with_censored_rows": int(r.loc[r["event"] == 0, "episode_id"].nunique()),
                "rows_substituted_by_h1": int(r["substituted"].sum()),
            }
        )
    pd.DataFrame(counts).to_csv(OUT / "episode_counts.csv", index=False)
    return rows, episodes, city, short


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------
def rsf_available() -> bool:
    try:
        import sksurv  # noqa: F401
    except ImportError:
        return False
    return True


def fit_rsf(train: pd.DataFrame, t0: float) -> tuple[Any, pd.Series]:
    from sksurv.ensemble import RandomSurvivalForest
    from sksurv.util import Surv

    x = ee.feature_frame(train)
    med = x.median()
    rng = np.random.default_rng(ee.RANDOM_STATE)
    take = np.sort(rng.choice(len(x), size=min(ee.RSF_MAX_TRAIN_ROWS, len(x)), replace=False))
    y = Surv.from_arrays(event=train["event"].to_numpy()[take] == 1, time=train["time_h"].to_numpy(dtype=float)[take])
    _log(f"fit RSF on {len(take)} train rows", t0)
    est = RandomSurvivalForest(**ee.RSF_PARAMS).fit(x.iloc[take].fillna(med), y)
    return est, med


def rsf_hourly_cdf(est, med: pd.Series, df: pd.DataFrame) -> np.ndarray:
    x = ee.feature_frame(df).fillna(med)
    surv = est.predict_survival_function(x, return_array=True)  # (n, len(unique_times_))
    times = np.asarray(est.unique_times_, dtype=float)
    grid = np.arange(1, ee.MAX_HORIZON + 1, dtype=float)
    pos = np.searchsorted(times, grid, side="right") - 1
    s = np.where(pos[None, :] >= 0, surv[:, np.clip(pos, 0, None)], 1.0)
    return np.maximum.accumulate(1.0 - s, axis=1)


def predictions_for(name: str, bundle: dict, df: pd.DataFrame) -> dict[str, np.ndarray]:
    """p_knots, hourly CDF and quantiles for one model."""
    if name == "km":
        hourly = ee.km_cdf(bundle["km"], df["episode_season"], df["hours_so_far"], range(1, ee.MAX_HORIZON + 1))
        knots = ee.knots_from_hourly(hourly)
    elif name == "histgb":
        knots = ee.predict_cdf(bundle["histgb"], df, bundle.get("feature_cols", list(ee.FEATURE_COLS)))
        hourly = ee.interpolate_cdf(knots)
    elif name == "rsf":
        hourly = rsf_hourly_cdf(bundle["rsf"], bundle["rsf_medians"], df)
        knots = ee.knots_from_hourly(hourly)
    else:
        raise ValueError(name)
    return {"p_knots": knots, "hourly": hourly, **ee.summarize_cdf(hourly)}


def brier_mean_only(rows: pd.DataFrame, knots: np.ndarray, g: np.ndarray) -> float:
    w = ee.unit_weights(rows["episode_id"])
    ev, th = rows["event"].to_numpy(), rows["time_h"].to_numpy()
    vals = [
        (w * ee.brier_terms(knots[:, ee.HORIZONS.index(h)], ev, th, h, g)).sum() / w.sum() for h in ee.BRIER_HORIZONS
    ]
    return float(np.mean(vals))


SENTINEL_DIR = OUT / "sentinel_ablation"


def stage_fit(t0: float, *, skip_rsf: bool = False, feature_set: str = "base") -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    cols = list(ee.feature_cols_for(feature_set))
    groups = {k: list(v) for k, v in ee.feature_groups_for(feature_set).items()}
    round2: dict[str, Any] | None = None
    if feature_set == "sentinel":
        # Only after the round-2 rule said ADOPT (scripts/run_sentinel_downstream.py).
        round2 = _read_json(SENTINEL_DIR / "val_decision.json")
        if round2["decision"]["decision"] != "ADOPT_SENTINEL":
            raise SystemExit("--feature-set sentinel: the round-2 validation decision is not ADOPT_SENTINEL")
        if not skip_rsf:
            skip_rsf = True  # SENTINEL_ADOPT_RULE fixed the family to histgb
    rows, episodes, city, short = build_data(t0)
    if feature_set == "sentinel":
        from src.regional.features import load_beijing_reference, load_regional_weather

        _log("north-west sentinel group (H3a), joined at hour t", t0)
        rows = ee.add_sentinel_nw_features(rows, load_regional_weather(), load_beijing_reference())
    rows.to_parquet(CACHE, index=False)
    short.to_parquet(CACHE.with_name("episode_end_short_runs_cache.parquet"), index=False)
    episodes.to_parquet(CACHE.with_name("episode_end_episodes_cache.parquet"), index=False)
    city.to_parquet(CACHE.with_name("episode_end_city_cache.parquet"), index=False)

    train = rows.loc[rows["split"] == "train"].reset_index(drop=True)
    val = rows.loc[rows["split"] == "val"].reset_index(drop=True)
    g = ee.censoring_curve(train)
    km = ee.fit_km_by_season(episodes)
    _log(f"fit HistGB on {len(train)} train rows, horizons {ee.HORIZONS}", t0)
    fit_start = time.time()
    histgb = ee.fit_horizon_models(train, g, cols)
    histgb_seconds = time.time() - fit_start
    bundle: dict[str, Any] = {
        "model_version": ee.MODEL_VERSION,
        "horizons": list(ee.HORIZONS),
        "feature_set": feature_set,
        "feature_cols": cols,
        "feature_groups": groups,
        "km": km,
        "censoring_curve": g,
        "histgb": histgb,
        "created_at": _utc_now(),
    }
    rsf_info: dict[str, Any] = {"tried": False}
    if skip_rsf:
        rsf_info["reason"] = ("not refit: the round-2 rule (SENTINEL_ADOPT_RULE) fixed the family to histgb; "
                              "RSF lost to histgb on validation in round 1" if feature_set == "sentinel"
                              else "skipped by --skip-rsf")
    elif not rsf_available():
        rsf_info["reason"] = "scikit-survival not installed"
    else:
        fit_start = time.time()
        rsf, med = fit_rsf(train, t0)
        bundle["rsf"], bundle["rsf_medians"] = rsf, med
        rsf_info = {"tried": True, "fit_seconds": round(time.time() - fit_start, 1), "params": ee.RSF_PARAMS,
                    "train_rows_used": min(ee.RSF_MAX_TRAIN_ROWS, len(train))}

    _log("score validation", t0)
    names = ["km", "histgb"] + (["rsf"] if "rsf" in bundle else [])
    val_scores = {}
    val_city = {}
    for name in names:
        pr = predictions_for(name, bundle, val)
        val_scores[name] = ee.point_scores(val, pr, g, "episode_id")
        val_city[name] = ee.point_scores(val, pr, g, "city_episode_id")
    main = ee.choose_model({k: v["brier_mean"] for k, v in val_scores.items() if k != "km"})
    _log(f"main model by MODEL_RULE: {main}", t0)
    if main != "rsf":
        bundle.pop("rsf", None)
        bundle.pop("rsf_medians", None)
    bundle["main_model"] = main

    _log("grouped permutation importance on validation", t0)
    x_val = ee.feature_frame(val, cols)

    def score_fn(x: pd.DataFrame) -> float:
        if main == "histgb":
            knots = ee.predict_cdf(bundle["histgb"], x, cols)
        else:
            frame = val.copy()
            frame.loc[:, list(ee.FEATURE_COLS)] = x.to_numpy()
            knots = predictions_for("rsf", bundle, frame)["p_knots"]
        return -brier_mean_only(val, knots, g)

    imp = grouped_permutation_importance(score_fn, x_val, groups, n_repeats=PERMUTATION_REPEATS, seed=PERMUTATION_SEED)
    imp["share"] = importance_shares(imp.set_index("group")["drop_mean"]).to_numpy()
    imp["group_vi"] = imp["group"].map(ee.GROUP_NAME_VI)
    imp["score"] = "minus mean IPCW Brier at 6/12/24 h (validation, each station episode weight 1)"
    imp.to_csv(OUT / "importance_groups.csv", index=False)

    joblib.dump(bundle, BUNDLE, compress=3)
    selection = {
        "created_at": _utc_now(),
        "rules": {"model": ee.MODEL_RULE, "risk": ee.RISK_RULE, "horizons": list(ee.HORIZONS),
                  "brier_horizons": list(ee.BRIER_HORIZONS), "quantiles": ee.QUANTILES,
                  "histgb_params": ee.HISTGB_PARAMS},
        "val_station": val_scores,
        "val_city": val_city,
        "main_model": main,
        "rsf": rsf_info,
        "histgb_fit_seconds": round(histgb_seconds, 1),
        "censoring_curve_G": {str(h): float(g[h]) for h in ee.HORIZONS},
        "n_rows": {"train": len(train), "val": len(val)},
        "feature_set": feature_set,
        "round2_sentinel_decision": None if round2 is None else {
            "file": "sentinel_ablation/val_decision.json", "rule": round2["rule"], **round2["decision"]},
    }
    _write_json(OUT / "val_selection.json", selection)
    meta = {
        "model_version": ee.MODEL_VERSION,
        "main_model": main,
        "model_label": MODEL_LABEL[main],
        "feature_set": feature_set,
        "feature_cols": cols,
        "horizons": list(ee.HORIZONS),
        "threshold": ee.THRESHOLD,
        "min_hours": ee.MIN_HOURS,
        "created_at": _utc_now(),
        "bundle": "bundle.joblib",
    }
    _write_json(MODEL_DIR / "metadata.json", meta)
    _log("fit stage done", t0)


# --------------------------------------------------------------------------
# Evaluate (test, once)
# --------------------------------------------------------------------------
def _flat_metrics(block: dict, split: str, level: str) -> list[dict]:
    out = []
    for name, metrics in block["models"].items():
        for m, v in metrics.items():
            out.append({"split": split, "level": level, "model": name, "metric": m, "point": v["point"],
                        "ci_lo": v["ci"][0], "ci_hi": v["ci"][1]})
    for name, metrics in block["differences"].items():
        for m, v in metrics.items():
            out.append({"split": split, "level": level, "model": name, "metric": m, "point": v["point"],
                        "ci_lo": v["ci"][0], "ci_hi": v["ci"][1]})
    return out


def check_round2_test(station: dict, city: dict, main: str) -> None:
    """The +sentinel test numbers were computed once by run_sentinel_downstream.py --stage test.
    Re-materialising them here must give the same values (same model, same rows), not a new reading."""
    ref = _read_json(SENTINEL_DIR / "test_scores.json")
    for level, block in (("station", station), ("city", city)):
        for m, v in block["models"][main].items():
            want = ref[level]["models"]["histgb_sentinel"][m]
            if abs(v["point"] - want["point"]) > 1e-9 or max(abs(a - b) for a, b in zip(v["ci"], want["ci"])) > 1e-9:
                raise SystemExit(f"test {level}/{m} differs from sentinel_ablation/test_scores.json")


VERDICT_RULE = (
    "On test, Δ = main model − KM of the mean IPCW Brier (6/12/24 h). MODEL_BETTER: the 95% CI of Δ "
    "is below 0 for both station episodes and city-wide episodes. MODEL_WORSE: the CI is above 0 for "
    "either. Otherwise NO_CLEAR_GAIN."
)


def verdict(station: dict, city: dict, main: str) -> str:
    key = f"{main}_minus_km"
    s = station["differences"][key]["brier_mean"]["ci"]
    c = city["differences"][key]["brier_mean"]["ci"]
    if s[0] > 0 or c[0] > 0:
        return "MODEL_WORSE"
    if s[1] < 0 and c[1] < 0:
        return "MODEL_BETTER"
    return "NO_CLEAR_GAIN"


def stage_evaluate(t0: float) -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    bundle = joblib.load(BUNDLE)
    main = bundle["main_model"]
    g = bundle["censoring_curve"]
    rows = pd.read_parquet(CACHE)
    short = pd.read_parquet(CACHE.with_name("episode_end_short_runs_cache.parquet"))
    train = rows.loc[rows["split"] == "train"].reset_index(drop=True)
    val = rows.loc[rows["split"] == "val"].reset_index(drop=True)
    test = rows.loc[rows["split"] == "test"].reset_index(drop=True)
    _log(f"score test once: {len(test)} rows, main = {main}", t0)
    preds = {name: predictions_for(name, bundle, test) for name in ("km", main)}
    station = ee.score_table(test, preds, g, "episode_id")
    city = ee.score_table(test, preds, g, "city_episode_id")
    per_station = []
    for st, sub in test.groupby("station_key"):
        m = (test["station_key"] == st).to_numpy()
        for name in ("km", main):
            pr = {k: v[m] for k, v in preds[name].items()}
            per_station.append({"station_key": int(st), "station_name": sub["station_name"].iloc[0], "model": name,
                                "episodes": int(sub["episode_id"].nunique()), "rows": int(m.sum()),
                                **ee.point_scores(sub.reset_index(drop=True), pr, g, "episode_id")})
    pd.DataFrame(per_station).to_csv(OUT / "per_station_test.csv", index=False)

    cols = list(bundle.get("feature_cols", ee.FEATURE_COLS))
    groups = bundle.get("feature_groups", {k: list(v) for k, v in ee.FEATURE_GROUPS.items()})
    if bundle.get("feature_set") == "sentinel":
        check_round2_test(station, city, main)
    _log("per-hour reasons for test rows", t0)
    x_test = ee.feature_frame(test, cols)
    x_train = ee.feature_frame(train, cols)
    bg = ee.sample_background(train)

    def predict_mean(x: pd.DataFrame) -> np.ndarray:
        if main == "histgb":
            return ee.restricted_mean(ee.interpolate_cdf(ee.predict_cdf(bundle["histgb"], x, cols)))
        frame = pd.DataFrame(x, columns=list(ee.FEATURE_COLS))
        return ee.restricted_mean(rsf_hourly_cdf(bundle["rsf"], bundle["rsf_medians"], frame))

    contrib = ee.group_contributions(predict_mean, x_test, test[["station_key", "season_code"]], x_train, bg,
                                     groups=groups)
    gcols = [c for c in contrib.columns if c != "m_x"]
    absval = contrib[gcols].abs().to_numpy()
    top_idx = absval.argmax(axis=1)
    top_group = np.array(gcols)[top_idx]
    top_value = contrib[gcols].to_numpy()[np.arange(len(contrib)), top_idx]

    # Predictions parquet: test rows (+ val rows for the record), plus short-run test hours.
    p = preds[main]
    out = test.loc[:, ["station_key", "station_name", "event_time_local", "split", "episode_id", "episode_start",
                       "city_episode_id", "hours_so_far", "pm25_ug_m3", "pm25_observed", "substituted", "event",
                       "time_h", "remaining_h", "censor_reason"]].copy()
    for j, h in enumerate(ee.HORIZONS):
        out[f"p_end_{h}h"] = p["p_knots"][:, j]
        out[f"km_p_end_{h}h"] = preds["km"]["p_knots"][:, j]
    for k in ("median", "lo", "hi"):
        out[f"pred_{k}_h"] = p[f"pred_{k}_h"]
        out[f"pred_{k}_beyond"] = p[f"pred_{k}_beyond"]
    out["pred_mean_h"] = p["pred_mean_h"]
    out["km_median_h"] = preds["km"]["pred_median_h"]
    out["km_median_beyond"] = preds["km"]["pred_median_beyond"]
    out["reason_group"] = top_group
    out["reason_group_vi"] = pd.Series(top_group).map(ee.GROUP_NAME_VI).to_numpy()
    out["reason_contribution_h"] = top_value
    out["reason_vi"] = [ee.reason_vi(gname, v) for gname, v in zip(top_group, top_value)]
    for gname in gcols:
        out[f"contrib_{gname}_h"] = contrib[gname].to_numpy()
    out["in_episode"] = True
    out["model_version"] = ee.MODEL_VERSION
    out["main_model"] = main
    sh = short.rename(columns={"run_hours": "hours_so_far"}).copy()
    sh["split"] = "test"
    sh["in_episode"] = False
    sh["model_version"] = ee.MODEL_VERSION
    sh["main_model"] = main
    full = pd.concat([out, sh], ignore_index=True, sort=False)
    full = full.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    full.to_parquet(PRED_PATH, index=False)

    _log("figures", t0)
    imp = pd.read_csv(OUT / "importance_groups.csv")
    plot_importance(imp, FIG / "importance_groups_val.png")
    plot_scores(station, city, main, FIG / "test_scores_vs_km.png")
    example = plot_example(out, FIG / "example_episode_test.png")

    selection = _read_json(OUT / "val_selection.json")
    counts = pd.read_csv(OUT / "episode_counts.csv")
    v = verdict(station, city, main)
    imp_sorted = imp.sort_values("drop_mean", ascending=False)
    reason_counts = pd.Series(top_group).map(ee.GROUP_NAME_VI).value_counts(normalize=True)
    metrics = {
        "created_at": _utc_now(),
        "model_version": ee.MODEL_VERSION,
        "main_model": main,
        "model_label": MODEL_LABEL[main],
        "threshold": ee.THRESHOLD,
        "min_hours": ee.MIN_HOURS,
        "max_horizon_h": ee.MAX_HORIZON,
        "within_hours": ee.WITHIN_HOURS,
        "horizons": list(ee.HORIZONS),
        "test_period": list(ee.SPLIT_RANGES["test"]),
        "verdict": v,
        "verdict_rule": VERDICT_RULE,
        "test": {"station": station, "city": city},
        "val": {"station": selection["val_station"], "city": selection["val_city"]},
        "importance_val": [
            {"group": r.group, "group_vi": r.group_vi, "drop_mean": r.drop_mean, "drop_std": r.drop_std, "share": r.share}
            for r in imp_sorted.itertuples(index=False)
        ],
        "test_reason_shares": reason_counts.to_dict(),
        "example_episode": example,
        "mode_forecast_weather": "not built: needs archived weather forecasts (plan H4b, deferred)",
    }
    _write_json(OUT / "metrics.json", metrics)
    flat = _flat_metrics(station, "test", "station_episode") + _flat_metrics(city, "test", "city_episode")
    for level, block in (("station_episode", selection["val_station"]), ("city_episode", selection["val_city"])):
        for name, ms in block.items():
            for m, val_ in ms.items():
                flat.append({"split": "val", "level": level, "model": name, "metric": m, "point": val_,
                             "ci_lo": None, "ci_hi": None})
    pd.DataFrame(flat).to_csv(OUT / "metrics.csv", index=False)
    write_note(metrics, selection, counts, imp_sorted, pd.DataFrame(per_station), main)
    _log(f"evaluate stage done, verdict {v}", t0)


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------
def _style(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(GRID)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=INK_2, labelsize=9)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def plot_importance(imp: pd.DataFrame, path: Path) -> None:
    """Grouped permutation on validation: Brier increase when a group is shuffled, share as label."""
    d = imp.sort_values("drop_mean")
    val = d["drop_mean"].to_numpy() * 1000
    err = d["drop_std"].to_numpy() * 1000
    fig, ax = plt.subplots(figsize=(8.2, 3.9), dpi=170)
    y = np.arange(len(d))
    ax.barh(y, val, height=0.55, color=SERIES[0])
    ax.errorbar(val, y, xerr=err, fmt="none", ecolor=INK_2, elinewidth=1, capsize=2)
    pad = 0.02 * val.max()
    for yy, v, e, share in zip(y, val, err, d["share"]):
        ax.text(v + e + pad, yy, f"{share:.0%}", va="center", ha="left", fontsize=8.5, color=INK)
    ax.set_yticks(y, d["group_vi"])
    ax.tick_params(axis="y", length=0, labelsize=9)
    ax.set_xlim(0, (val + err).max() * 1.15)
    _style(ax)
    ax.set_xlabel("Brier tăng thêm khi xáo trộn nhóm (×1000) · nhãn = % độ quan trọng · tập validation",
                  color=INK_2, fontsize=8.5)
    ax.set_title("Nhóm đặc trưng nào quyết định lúc đợt ô nhiễm kết thúc", color=INK, fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_scores(station: dict, city: dict, main: str, path: Path) -> None:
    metrics = [("median_abs_error_h", "Sai số trung vị (giờ)", 1.0), ("within_3h", "Đúng trong ±3 giờ (%)", 100.0),
               ("c_index", "C-index", 1.0), ("brier_mean", "Brier TB 6/12/24 h", 1.0)]
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.3), dpi=150, sharey=True)
    for ax, (m, label, scale) in zip(axes, metrics):
        for i, block in enumerate((station, city)):
            for j, (name, color) in enumerate(((main, SERIES[0]), ("km", SERIES[1]))):
                v = block["models"][name][m]
                lo, hi = v["ci"]
                ax.errorbar(v["point"] * scale, i * 3 + j, xerr=[[(v["point"] - lo) * scale], [(hi - v["point"]) * scale]],
                            fmt="o", color=color, ecolor=color, markersize=6, capsize=3)
        _style(ax)
        ax.set_title(label, fontsize=9, color=INK, loc="left")
    axes[0].set_yticks([0.5, 3.5])
    axes[0].set_yticklabels(["Theo trạm", "Cả thành phố\n(mỗi đợt 1 phiếu)"])
    axes[0].set_ylim(-1, 5)
    axes[0].invert_yaxis()
    handles = [plt.Line2D([], [], marker="o", color=c, linestyle="") for c in SERIES]
    fig.legend(handles, [MODEL_LABEL[main], MODEL_LABEL["km"]], loc="lower center", ncol=2, frameon=False, fontsize=8)
    fig.suptitle("Tập kiểm tra 07–12/2016, khoảng tin cậy 95% bootstrap theo đợt", fontsize=10, color=INK, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0.08, 1, 0.93))
    fig.savefig(path)
    plt.close(fig)


def plot_example(test_out: pd.DataFrame, path: Path) -> dict | None:
    """Longest test station episode whose end was observed (picked by length only)."""
    ended = test_out.groupby("episode_id").agg(n=("event", "size"), ended=("event", "max"))
    ended = ended.loc[ended["ended"] == 1]
    if ended.empty:
        return None
    eid = ended.sort_values(["n"], ascending=False).index[0]
    d = test_out.loc[test_out["episode_id"] == eid].sort_values("event_time_local")
    d = d.loc[d["event"] == 1]
    fig, ax = plt.subplots(figsize=(8, 3.4), dpi=150)
    x = pd.to_datetime(d["event_time_local"])
    ax.fill_between(x, d["pred_lo_h"], d["pred_hi_h"], color=SERIES[0], alpha=0.18, linewidth=0, label="Khoảng (P 0,25–0,75)")
    ax.plot(x, d["pred_median_h"], color=SERIES[0], linewidth=2, label="Mô hình: trung vị dự kiến")
    ax.plot(x, d["km_median_h"], color=SERIES[1], linewidth=2, label="Kaplan–Meier: trung vị")
    ax.plot(x, d["remaining_h"], color=INK, linewidth=1.5, linestyle="--", label="Thực tế còn lại")
    _style(ax)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_ylabel("Giờ còn lại", color=INK_2, fontsize=9)
    ax.set_title(f"Một đợt dài trong tập kiểm tra: {d['station_name'].iloc[0]}, bắt đầu {pd.Timestamp(d['episode_start'].iloc[0]):%d/%m/%Y %H}h",
                 fontsize=10, color=INK, loc="left")
    ax.legend(frameon=False, fontsize=8, loc="upper right")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return {"episode_id": eid, "station_name": d["station_name"].iloc[0], "hours_scored": int(len(d)),
            "rule": "longest test station episode with an observed end"}


# --------------------------------------------------------------------------
# Decision note
# --------------------------------------------------------------------------
def _f(v, nd=3) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "—"
    return f"{v:.{nd}f}"


def _ci(block: dict, nd=3, scale=1.0) -> str:
    return f"{_f(block['point'] * scale, nd)} [{_f(block['ci'][0] * scale, nd)}; {_f(block['ci'][1] * scale, nd)}]"


def _md_table(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.itertuples(index=False):
        out.append("| " + " | ".join("—" if pd.isna(v) else str(v) for v in row) + " |")
    return "\n".join(out)


def round2_section() -> list[str]:
    """Round 2 (north-west sentinel group): numbers from sentinel_ablation/*.json only."""
    dec = _read_json(SENTINEL_DIR / "val_decision.json")
    test = _read_json(SENTINEL_DIR / "test_scores.json")
    sens_path = SENTINEL_DIR / "val_lag_sensitivity.json"
    sens = _read_json(sens_path) if sens_path.is_file() else None
    out = ["## Round 2: north-west sentinel group (H3a) added\n"]
    out.append(f"- **Decision: {dec['decision']['decision']}.** Rule (`episode_end.SENTINEL_ADOPT_RULE`, written "
               f"before the +sentinel model was scored): {dec['rule']}")
    out.append(f"- Group `{ee.GROUP_SENTINEL}` ({ee.GROUP_NAME_VI[ee.GROUP_SENTINEL]}): "
               f"{len(ee.SENTINEL_FEATURE_COLS)} columns. Zhangjiakou (near ring) and Erenhot (far ring), all per-point "
               "values and 3/6/12 h changes, plus each ring's NW − Beijing pressure and temperature and the "
               "strong-north-wind flag at 2.0 m/s (both rings and the threshold come from the H3a val-only ablation). "
               "Read at hour t only.")
    out.append("- The base refit reproduced the round-1 model on validation exactly (max |Δp| "
               f"{dec['base_reproduction']['max_abs_p_knots_diff_vs_deployed_val']:.1e}). RSF was not refit: the rule "
               "fixed the family to HistGB (RSF lost to HistGB on validation in round 1).")
    out.append("- Test 2016 H2 was read **once** for the +sentinel model, by `scripts/run_sentinel_downstream.py "
               "--stage test` (`sentinel_ablation/test_scores.json`). The test tables in this note re-materialise "
               "that same evaluation (the script checks the numbers are identical); they are not a second reading.\n")
    rows = (("brier_mean", "Brier TB 6/12/24 h", 4, 1.0), ("c_index", "C-index", 3, 1.0),
            ("median_abs_error_h", "Sai số tuyệt đối trung vị (giờ)", 2, 1.0), ("within_3h", "Đúng trong ±3 giờ (%)", 1, 100.0))
    for split_name, blocks in (("Validation 2016 H1 (decision)", (("station", dec["val_station"]), ("city", dec["val_city"]))),
                               ("Test 2016 H2 (read once)", (("station", test["station"]), ("city", test["city"])))):
        out.append(f"**{split_name}** — Δ = +sentinel − round-1 HistGB, 95% episode-bootstrap CI.\n")
        out.append("| Level | Metric | Round-1 HistGB | +sentinel | Δ |")
        out.append("|---|---|---|---|---|")
        for level, block in blocks:
            diffs = block.get("differences_vs_current", block.get("differences"))
            d = diffs["histgb_sentinel_minus_histgb_base"]
            for m, label, nd, sc in rows:
                out.append(f"| {level} | {label} | {_f(block['models']['histgb_base'][m]['point'] * sc, nd)} | "
                           f"{_f(block['models']['histgb_sentinel'][m]['point'] * sc, nd)} | {_ci(d[m], nd, sc)} |")
        out.append("")
    dt = test["station"]["differences_vs_current"]["histgb_sentinel_minus_histgb_base"]["brier_mean"]["point"]
    dv = dec["val_station"]["differences"]["histgb_sentinel_minus_histgb_base"]["brier_mean"]["point"]
    city_ci = test["city"]["differences_vs_current"]["histgb_sentinel_minus_histgb_base"]["brier_mean"]["ci"]
    out.append(f"Station mean Brier gain: {dt:+.4f} on test vs {dv:+.4f} on validation ({dt / dv:.0%} of it). "
               f"City-wide episodes ({test['city']['n_units']} test votes): Δ mean Brier CI "
               f"[{city_ci[0]:+.4f}, {city_ci[1]:+.4f}]" + (", which includes 0" if city_ci[0] <= 0 <= city_ci[1] else "")
               + ". Read the test row, not the validation row, as the size of the effect.\n")
    if sens:
        out.append("**Look-ahead sensitivity (validation only, not used for the decision).** The same +sentinel fit "
                   "with the sentinel and Beijing series read k hours earlier (features at t from hours ≤ t − k):\n")
        out.append("| Sentinel read | Val station Brier mean | Δ vs round-1 HistGB |")
        out.append("|---|---|---|")
        out.append(f"| at t (as deployed) | {_f(sens['lag_0_from_val_decision'], 4)} | "
                   f"{_f(sens['lag_0_from_val_decision'] - sens['base_val_brier_mean'], 4)} |")
        for k, v in sens["lags"].items():
            b = v["val_station"]["brier_mean"]
            out.append(f"| {k} h earlier | {_f(b, 4)} | {_f(b - sens['base_val_brier_mean'], 4)} |")
        out.append("")
        if "12" in sens["lags"]:
            g0 = sens["base_val_brier_mean"] - sens["lag_0_from_val_decision"]
            g12 = sens["base_val_brier_mean"] - sens["lags"]["12"]["val_station"]["brier_mean"]
            out.append(f"Read 12 h earlier, every ERA5 value used at t comes from an analysis window that closed by t, "
                       f"and {g12 / g0:.0%} of the validation gain remains: the gain is not only reanalysis "
                       "look-ahead, but the rest of it would not exist in real time.\n")
    align_path = ROOT / "artifacts" / "regional" / "time_alignment_check.json"
    align_txt = ""
    if align_path.is_file():
        al = _read_json(align_path)["corr_of_hourly_change_by_lag"]
        align_txt = (" Time stamps (`artifacts/regional/time_alignment_check.json`): the hourly change of ERA5 "
                     "temperature at the Beijing centre correlates with the UCI station mean as "
                     f"{al['-1']:.3f} when ERA5 is taken 1 h later, {al['0']:.3f} at the same hour and {al['1']:.3f} "
                     "1 h earlier, so the ERA5 stamp may lead the UCI stamp by up to about half an hour.")
    out.append("- **Caveat (reanalysis).** " + dec["caveat"] + align_txt + " An episode ends when a cold front "
               "arrives, which is what a few hours of look-ahead would reveal. The +sentinel numbers are an upper "
               "bound for a real-time system.\n")
    return out


def write_note(metrics: dict, selection: dict, counts: pd.DataFrame, imp: pd.DataFrame, per_station: pd.DataFrame, main: str) -> None:
    st, ci = metrics["test"]["station"], metrics["test"]["city"]
    rows_ = [("median_abs_error_h", "Sai số tuyệt đối trung vị (giờ), đợt không bị kiểm duyệt", 2, 1.0),
             ("within_3h", "Đúng trong ±3 giờ (%)", 1, 100.0),
             ("c_index", "C-index", 3, 1.0),
             ("brier_6h", "Brier IPCW tại 6 h", 4, 1.0),
             ("brier_12h", "Brier IPCW tại 12 h", 4, 1.0),
             ("brier_24h", "Brier IPCW tại 24 h", 4, 1.0),
             ("brier_mean", "Brier TB 6/12/24 h (thước đo chọn)", 4, 1.0)]
    key = f"{main}_minus_km"
    lines = []
    lines.append("# H3b — Dự kiến bao giờ đợt ô nhiễm kết thúc: decision note\n")
    lines.append(f"Generated by `scripts/run_episode_end.py` at {metrics['created_at']}. Every number below is read from "
                 "files in this folder (`metrics.json`, `val_selection.json`, `episode_counts.csv`, "
                 "`importance_groups.csv`, `per_station_test.csv`).\n")
    lines.append("## Decision\n")
    lines.append(f"- Verdict (rule fixed before the test run): **{metrics['verdict']}**. {metrics['verdict_rule']}")
    lines.append(f"- Main model (validation, `MODEL_RULE`): **{MODEL_LABEL[main]}** (`{main}`).")
    rsf = selection["rsf"]
    if rsf.get("tried"):
        kept = "kept" if main == "rsf" else "not kept (lost on validation)"
        lines.append(f"- Random Survival Forest (scikit-survival, outside the course): tried, {kept}. "
                     f"Validation mean Brier: RSF {_f(selection['val_station']['rsf']['brier_mean'], 4)} vs HistGB "
                     f"{_f(selection['val_station']['histgb']['brier_mean'], 4)}.")
    else:
        lines.append(f"- Random Survival Forest: not tried ({rsf.get('reason')}).")
    lines.append("- Mode (B) with forecast weather is **not built**: it needs archived weather forecasts (plan H4b, "
                 "deferred). Every input is read at hour t or earlier.\n")
    if selection.get("feature_set") == "sentinel":
        lines.extend(round2_section())
    lines.append("## Source\n")
    lines.append("- PM2.5: H1 causal series `pm25_used` from `artifacts/quality/virtual_series.parquet` (observed value, "
                 "or the virtual-station value where the causal detector fired at that hour). Weather and wind: raw "
                 "UCI PRSA files. Neighbours/upwind: `add_flip_features` (src/classification/flip.py).")
    lines.append("- Episodes: `episode_catalog` (src/classification/onset.py) on that series: PM2.5 ≥ 115 for ≥ 3 "
                 "consecutive hours, a missing hour breaks the run. City-wide: ≥ 6 stations ≥ 115 at the same hour "
                 "for ≥ 3 hours.")
    lines.append("- Split: train 2013-03 → 2015-12, val 2016 H1, test 2016 H2 (`src/forecasting/constants.py`).\n")
    lines.append("## Rule\n")
    lines.append("- Rows: every hour t of an episode once the run has lasted 3 hours at t (`hours_so_far ≥ 3`). "
                 "The first two hours are left out: at those hours nobody knows yet that the run will reach 3 hours, "
                 "so keeping them would leak the episode definition into the label.")
    lines.append("- Target: hours from t to the first hour < 115. Known only if that hour is observed and inside "
                 "t's split (`rows_inside_split` with the end hour as deadline). Otherwise censored: cut by a "
                 "missing hour or by the split end. Censored rows stay; for them only the part known to be ≥ 115 "
                 "is used (labels at horizons after the cut are unknown, IPCW weight 0 in the Brier score; no "
                 "absolute error is computed for them).")
    lines.append(f"- Kaplan–Meier baseline: one duration curve per season of the episode start, train episodes, "
                 "P(ended within h | d hours so far) = 1 − S(d + h − 1) / S(d − 1).")
    lines.append(f"- Main model: one HistGB per horizon {tuple(ee.HORIZONS)} (3/6/12/24 from the plan; 1, 2, 48 "
                 "add resolution), label \"ended within h\", train rows with a known label, IPCW weights; same "
                 "hyper-parameters as the locked alert model (not tuned). Probabilities forced non-decreasing "
                 "across horizons (running maximum).")
    lines.append(f"- Median = first whole hour where the CDF (linear between knots) reaches 0.5; interval at 0.25 "
                 f"and 0.75. If the CDF stays below the level at {ee.MAX_HORIZON} h the value is \"more than "
                 f"{ee.MAX_HORIZON} h\" and is scored as {ee.MAX_HORIZON}.")
    lines.append(f"- {ee.MODEL_RULE}")
    lines.append(f"- {ee.RISK_RULE}")
    lines.append("- Scoring: station level = each station episode has total weight 1 (bootstrap unit = station "
                 "episode). City-wide = station-hours inside a city-wide episode, each city-wide episode has total "
                 "weight 1 (bootstrap unit = city-wide episode, one vote per episode). 1,000 resamples, percentile "
                 "95% CI. The target is always the station's own remaining time.\n")
    lines.append("## Episode counts\n")
    lines.append(_md_table(counts))
    lines.append("")
    lines.append("## Test (2016 H2), scored once\n")
    head = f"| Metric | {MODEL_LABEL[main]} | Kaplan–Meier | Δ model − KM |"
    for lvl_name, block in (("Station episodes", st), ("City-wide episodes (one vote each)", ci)):
        lines.append(f"**{lvl_name}**: {block['n_units']} episodes, {block['n_rows']} hours, "
                     f"{block['n_rows_end_observed']} with an observed end.\n")
        lines.append(head)
        lines.append("|---|---|---|---|")
        for m, label, nd, sc in rows_:
            lines.append(f"| {label} | {_ci(block['models'][main][m], nd, sc)} | {_ci(block['models']['km'][m], nd, sc)} | "
                         f"{_ci(block['differences'][key][m], nd, sc)} |")
        lines.append("")
    lines.append("## Validation (point values, used for the choices)\n")
    vs = selection["val_station"]
    lines.append("| Model | MedAE (h) | ±3 h | C-index | Brier mean |")
    lines.append("|---|---|---|---|---|")
    for name, s in vs.items():
        lines.append(f"| {MODEL_LABEL.get(name, name)} | {_f(s.get('median_abs_error_h'), 2)} | "
                     f"{_f(100 * s.get('within_3h', float('nan')), 1)}% | {_f(s['c_index'])} | {_f(s['brier_mean'], 4)} |")
    lines.append("")
    lines.append("## Importance (grouped permutation, validation)\n")
    lines.append("Score: mean IPCW Brier at 6/12/24 h; drop = how much worse it gets when the group's columns are "
                 "shuffled together. Share = share of the summed positive drops.\n")
    lines.append("| Group | Brier increase | ± sd | Share |")
    lines.append("|---|---|---|---|")
    for r in imp.itertuples(index=False):
        lines.append(f"| {r.group_vi} | {_f(r.drop_mean, 5)} | {_f(r.drop_std, 5)} | {r.share:.1%} |")
    top = imp.iloc[0]
    wind = imp.loc[imp["group"] == ee.GROUP_WIND].iloc[0]
    lines.append("")
    lines.append(f"The group with the largest effect is **{top.group_vi}** ({top.share:.1%}). Wind (direction, speed, "
                 f"change of direction over 3–6 h) has {wind.share:.1%}. The plan expected wind to decide the end; "
                 "the table above is what the numbers say.\n")
    if (imp["group"] == ee.GROUP_SENTINEL).any():
        sen = imp.loc[imp["group"] == ee.GROUP_SENTINEL].iloc[0]
        r1 = SENTINEL_DIR / "round1_base" / "importance_groups.csv"
        r1_txt = ""
        if r1.is_file():
            old = pd.read_csv(r1).set_index("group")["share"]
            r1_txt = (f" In round 1 (no sentinel group) the neighbour/upwind group had {old[ee.GROUP_SPATIAL]:.1%} and "
                      f"wind {old[ee.GROUP_WIND]:.1%}.")
        lines.append(f"With the north-west sentinel group in the model, that group has {sen.share:.1%} of the summed "
                     f"Brier increase.{r1_txt} Part of what station wind carried before now sits in the sentinel "
                     "group (both describe the same air mass); permutation shares of correlated groups are not "
                     "additive.\n")
    shares = metrics["test_reason_shares"]
    lines.append("Main reason shown per test hour (largest |contribution| in hours vs a typical episode hour of the "
                 "same station and season): " + ", ".join(f"{k} {v:.1%}" for k, v in shares.items()) + ".\n")
    lines.append("## Per station (test, point values)\n")
    ps = per_station.pivot_table(index="station_name", columns="model", values=["median_abs_error_h", "within_3h"])
    ps.columns = [f"{a} · {b}" for a, b in ps.columns]
    lines.append(_md_table(ps.round(3).reset_index()))
    lines.append("")
    lines.append("## Limits\n")
    lines.append("- The plan's forecast-weather mode (B) is not built (needs H4b). The model only knows the weather "
                 "up to t, so a front arriving in 10 hours is invisible to it.")
    lines.append("- Censoring by missing hours is not random (instruments fail more in some conditions); IPCW with "
                 "one censoring curve assumes it is.")
    lines.append("- Hours of one episode are strongly dependent, and station episodes inside one regional event are "
                 "too; the city-wide bootstrap is the more honest interval.")
    lines.append("- The upwind features use wind direction, so part of the wind information also sits in the "
                 "neighbour/upwind group.")
    lines.append(f"- Quantiles beyond {ee.MAX_HORIZON} h are capped; the knots are coarse after 12 h, so long "
                 "remaining times are read off a straight line between 12, 24 and 48 h.")
    lines.append("- Per-hour reasons swap one group at a time against same-station, same-season train hours; "
                 "contributions are not additive.")
    (OUT / "decision_note.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# Load
# --------------------------------------------------------------------------
def stage_note(t0: float) -> None:
    """Rewrite decision_note.md from the files the evaluate stage saved (no fit, no scoring)."""
    metrics = _read_json(OUT / "metrics.json")
    selection = _read_json(OUT / "val_selection.json")
    counts = pd.read_csv(OUT / "episode_counts.csv")
    imp = pd.read_csv(OUT / "importance_groups.csv").sort_values("drop_mean", ascending=False)
    per_station = pd.read_csv(OUT / "per_station_test.csv")
    write_note(metrics, selection, counts, imp, per_station, metrics["main_model"])
    _log("decision note rewritten from saved artifacts", t0)


def stage_load() -> dict:
    from src.classification.persist_episode_end import load_episode_end_to_staging

    return load_episode_end_to_staging()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stage", choices=("fit", "evaluate", "load", "note", "all"), default="all",
                    help="all = fit + evaluate (no database); note = rewrite decision_note.md from saved files")
    ap.add_argument("--skip-rsf", action="store_true", help="do not try the Random Survival Forest")
    ap.add_argument("--feature-set", choices=ee.FEATURE_SETS, default="base",
                    help="fit stage: base = FEATURE_COLS; sentinel = + north-west sentinel group (H3a). sentinel "
                         "needs the round-2 decision ADOPT_SENTINEL in sentinel_ablation/val_decision.json")
    args = ap.parse_args(argv)
    t0 = time.time()
    if args.stage in ("fit", "all"):
        stage_fit(t0, skip_rsf=args.skip_rsf, feature_set=args.feature_set)
    if args.stage in ("evaluate", "all"):
        stage_evaluate(t0)
    if args.stage == "note":
        stage_note(t0)
    if args.stage == "load":
        print(json.dumps(stage_load(), ensure_ascii=False, indent=2, default=str))
    _log("done", t0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
