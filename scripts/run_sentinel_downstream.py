#!/usr/bin/env python3
"""Round 2 of plan v3: the H3a sentinel group inside H2 (t+1 flip) and H3b (episode end).

Plan §4.2 asks for the flip model "with and without" the sentinel group, §5 asks for
the ablation in H2, H3 and H3b ("ra số nào báo số đó"), §7 names the north-west
sentinels for H3b. This script runs those two ablations. H3 (multi-horizon) is not
touched here.

Stages:
  val      fit base and +sentinel on train, score validation only, apply the rule
           written in code before this run (flip.SENTINEL_ADOPT_RULE,
           episode_end.SENTINEL_ADOPT_RULE) and write the decision. Test is not read.
  test     only for a task whose saved decision is ADOPT_SENTINEL, and only once
           (stops if a test file already exists): score test for +sentinel against
           the current model and the reference models.
  summary  artifacts/regional/ablation_downstream.csv from the saved JSON files.

    python scripts/run_sentinel_downstream.py --task all --stage val
    python scripts/run_sentinel_downstream.py --task all --stage test
    python scripts/run_sentinel_downstream.py --stage summary

Outputs: artifacts/classification_v3/flip/sentinel_ablation/,
artifacts/classification_v3/episode_end/sentinel_ablation/, artifacts/regional/ablation_downstream.csv.
The deployed bundles, predictions and marts are not written by this script.

Caveat carried into every output: the sentinel weather is ERA5 reanalysis
(Open-Meteo archive). ERA5 assimilates observations in 12-hour windows, so the
value at t is partly informed by observations a few hours after t. Gains here are
an upper bound for a real-time system.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "4")

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import f1_score  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.classification.episode_end as ee  # noqa: E402
from src.classification.block_bootstrap import (  # noqa: E402
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    paired_day_bootstrap,
)
from src.classification.constants import ALERT_TARGET_COL  # noqa: E402
from src.classification.flip import (  # noqa: E402
    F1_NON_INFERIORITY,
    FLIP_FEATURE_COLS,
    FLIP_ZONE,
    MAIN_FAMILY,
    SENTINEL_ABLATION_VARIANT,
    SENTINEL_ADOPT_RULE,
    SENTINEL_FEATURES,
    SENTINEL_NORTH_WIND_THRESHOLD_M_S,
    SENTINEL_RINGS,
    TAU_RULE,
    add_flip_features,
    add_sentinel_features,
    combine,
    flip_feature_frame,
    in_zone,
    load_flip_bundle,
    positive_proba,
    predict_flip,
    purge_to_split,
    sentinel_adopt_decision,
    state_now,
    switch_label,
    switch_proba,
)
from src.classification.importance import (  # noqa: E402
    GROUP_SLUG,
    group_columns,
    grouped_permutation_importance,
    importance_shares,
)
from src.classification.models import feature_frame  # noqa: E402
from src.classification.target import add_alert_target  # noqa: E402
from src.regional.constants import CHOSEN_NORTH_WIND_THRESHOLD_M_S, CHOSEN_RINGS  # noqa: E402
from src.regional.features import load_beijing_reference, load_regional_weather  # noqa: E402

FLIP_DIR = ROOT / "artifacts" / "classification_v3" / "flip"
FLIP_OUT = FLIP_DIR / "sentinel_ablation"
EE_DIR = ROOT / "artifacts" / "classification_v3" / "episode_end"
EE_OUT = EE_DIR / "sentinel_ablation"
REGIONAL = ROOT / "artifacts" / "regional"
H3A_REPORT = REGIONAL / "ablation_report.json"
FLIP_CANDIDATE_DIR = ROOT / "models" / "pm25_alert_v3_flip_sentinel_candidate"
EE_CANDIDATE_DIR = ROOT / "models" / "pm25_episode_end_v3_sentinel_candidate"
MATRIX = ROOT / "artifacts" / "forecasting" / "feature_matrix_v2.parquet"
STATIONS = ROOT / "data" / "raw" / "reference" / "stations.csv"
WIND = ROOT / "artifacts" / "forecasting" / "upwind_poc" / "wind_panel.parquet"
OLD_MODEL = ROOT / "models" / "pm25_alert" / "model.joblib"
EE_CACHE = ROOT / "data" / "temp" / "episode_end_rows_cache.parquet"
EE_EPISODES_CACHE = ROOT / "data" / "temp" / "episode_end_episodes_cache.parquet"
EE_BUNDLE = ROOT / "models" / "pm25_episode_end_v3" / "bundle.joblib"

PERMUTATION_REPEATS = 5
PERMUTATION_SEED = 42
CAVEAT = (
    "Sentinel weather is ERA5 reanalysis (Open-Meteo archive). ERA5 assimilates observations in 12-hour "
    "windows, so the value at hour t is partly informed by observations a few hours after t. Any gain is an "
    "upper bound for a real-time system, which would only have the analysis or forecast available at t."
)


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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_jsonable(payload), indent=2, ensure_ascii=False), encoding="utf-8")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _flip_script():
    """The H2 run script's fit/tune/score helpers (same code that produced the deployed model)."""
    spec = importlib.util.spec_from_file_location("run_classification_flip", ROOT / "scripts" / "run_classification_flip.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_h3a_choices() -> dict[str, Any]:
    """The constants used here must be what the H3a ablation chose."""
    rep = _read_json(H3A_REPORT)
    thr = float(rep["north_wind_threshold_m_s"])
    rings = ("near", "far") if rep["far_ring_decision"] == "KEEP_FAR" else ("near",)
    if thr != CHOSEN_NORTH_WIND_THRESHOLD_M_S or tuple(rings) != tuple(CHOSEN_RINGS):
        raise SystemExit(f"H3a report says threshold {thr}, rings {rings}; constants say "
                         f"{CHOSEN_NORTH_WIND_THRESHOLD_M_S}, {CHOSEN_RINGS}. Stop.")
    if tuple(SENTINEL_RINGS) != tuple(CHOSEN_RINGS) or SENTINEL_NORTH_WIND_THRESHOLD_M_S != thr:
        raise SystemExit("flip sentinel constants differ from the H3a choice")
    return {"north_wind_threshold_m_s": thr, "rings": list(rings), "far_ring_decision": rep["far_ring_decision"]}


def load_sentinel_sources() -> tuple[pd.DataFrame, pd.DataFrame]:
    return load_regional_weather(), load_beijing_reference()


# ==========================================================================
# H2 — flip model, base vs +sentinel
# ==========================================================================
def build_flip_frame(t0: float) -> pd.DataFrame:
    """Same rows and features as scripts/run_classification_flip.py, plus the sentinel group."""
    _log("H2: matrix, label t+1, locked model probabilities", t0)
    matrix = pd.read_parquet(MATRIX)
    labeled = add_alert_target(matrix, horizon=1)
    del matrix
    locked = joblib.load(OLD_MODEL)
    proba = locked["estimator"].predict_proba(feature_frame(labeled, locked["feature_cols"]))[:, 1]
    labeled["_proba_locked"] = proba
    labeled["_pred_locked"] = (proba >= float(locked["probability_cutoff"])).astype(int)
    _log("H2: flip features + purge", t0)
    stations = pd.read_csv(STATIONS)
    wind = pd.read_parquet(WIND)
    wind["event_time_local"] = pd.to_datetime(wind["event_time_local"])
    frame = add_flip_features(labeled, stations, wind)
    del labeled
    keep = purge_to_split(frame)
    frame = frame.loc[keep].reset_index(drop=True)
    keep_cols = ["station_key", "event_time_local", "split", "pm25_ug_m3", ALERT_TARGET_COL,
                 "_proba_locked", "_pred_locked", *FLIP_FEATURE_COLS]
    frame = frame.loc[:, list(dict.fromkeys(keep_cols))]
    _log("H2: sentinel group (both rings, north-wind flag 2.0 m/s), joined at hour t", t0)
    regional, beijing = load_sentinel_sources()
    frame = add_sentinel_features(frame, regional, beijing)
    return frame


def flip_val(t0: float) -> dict[str, Any]:
    h3a = check_h3a_choices()
    fs = _flip_script()
    FLIP_OUT.mkdir(parents=True, exist_ok=True)
    frame = build_flip_frame(t0)
    split = frame["split"].astype(str).to_numpy()
    train, val = split == "train", split == "val"
    pm = frame["pm25_ug_m3"].to_numpy(dtype=float)
    state = state_now(pm)
    y = frame[ALERT_TARGET_COL].to_numpy(dtype=int)
    pred_old = frame["_pred_locked"].to_numpy(dtype=int)
    proba_old = frame["_proba_locked"].to_numpy(dtype=float)
    old_val_f1 = float(f1_score(y[val], pred_old[val]))
    zone_mask = in_zone(pm, FLIP_ZONE)
    cols = {"base": list(FLIP_FEATURE_COLS), "sentinel": [*FLIP_FEATURE_COLS, *SENTINEL_FEATURES]}
    x = flip_feature_frame(frame, cols["sentinel"])
    coverage = {
        "sentinel_rows_all_nan": int(x.loc[:, list(SENTINEL_FEATURES)].isna().all(axis=1).sum()),
        "sentinel_cell_nan_share_by_split": {
            sp: float(x.loc[split == sp, list(SENTINEL_FEATURES)].isna().to_numpy().mean()) for sp in ("train", "val", "test")
        },
    }

    fits = {}
    for name in ("base", "sentinel"):
        _log(f"H2: fit {SENTINEL_ABLATION_VARIANT} [{name}] on train ({len(cols[name])} columns)", t0)
        fit = fs.fit_variant(MAIN_FAMILY, SENTINEL_ABLATION_VARIANT, None, x, state, y, train, val, zone_mask,
                             feature_cols=cols[name])
        fits[name] = fs.tune_on_val(fit, state, y, val)
        _log(f"  τ {fits[name]['tau_up']:.2f}/{fits[name]['tau_down']:.2f} val F1 {fits[name]['val_f1']:.6f} "
             f"switch acc {fits[name]['val_sb']['switch_all_accuracy']:.4f}", t0)

    # The base refit must be the deployed model.
    deployed = load_flip_bundle()
    _, p_dep = predict_flip(deployed, frame.loc[val].reset_index(drop=True))
    chosen_row = pd.read_csv(FLIP_DIR / "variants_val.csv").query("chosen == True").iloc[0]
    repro = {
        "max_abs_p_switch_diff_vs_deployed_bundle_val": float(np.max(np.abs(p_dep - fits["base"]["p_switch"][val]))),
        "tau_up": fits["base"]["tau_up"], "tau_down": fits["base"]["tau_down"],
        "deployed_tau": [float(deployed["tau_up"]), float(deployed["tau_down"])],
        "val_f1": fits["base"]["val_f1"], "variants_val_csv_f1": float(chosen_row["val_f1"]),
        "val_switch_accuracy": fits["base"]["val_sb"]["switch_all_accuracy"],
        "variants_val_csv_switch_accuracy": float(chosen_row["val_switch_accuracy"]),
    }
    repro["matches_deployed"] = bool(
        repro["max_abs_p_switch_diff_vs_deployed_bundle_val"] < 1e-9
        and [repro["tau_up"], repro["tau_down"]] == repro["deployed_tau"]
        and round(repro["val_f1"], 9) == round(repro["variants_val_csv_f1"], 9)
    )
    if not repro["matches_deployed"]:
        _write_json(FLIP_OUT / "val_reproduction_failed.json", repro)
        raise SystemExit("base refit does not reproduce the deployed v3_flip on validation; stop")
    _log("H2: base refit reproduces the deployed v3_flip on validation", t0)

    # Validation scores and paired day-block bootstrap (validation days).
    rows = []
    preds_val = {"v3_flip_base": fits["base"]["pred"][val], "v3_flip_sentinel": fits["sentinel"]["pred"][val],
                 "old_locked_histgb": pred_old[val], "persistence": state[val]}
    probas = {"v3_flip_base": fs.alert_proba_from_flip(state, fits["base"]["p_switch"])[val],
              "v3_flip_sentinel": fs.alert_proba_from_flip(state, fits["sentinel"]["p_switch"])[val],
              "old_locked_histgb": proba_old[val], "persistence": None}
    for name, pred in preds_val.items():
        r = fs.score_rows(name, "val", state[val], y[val], pred, probas[name])
        if name.startswith("v3_flip"):
            key = name.split("_")[-1]
            r.update({"tau_up": fits[key]["tau_up"], "tau_down": fits[key]["tau_down"], "n_features": len(cols[key])})
        rows.append(r)
    metrics = pd.DataFrame(rows)
    metrics.to_csv(FLIP_OUT / "metrics_val.csv", index=False)
    boot = paired_day_bootstrap(
        frame.loc[val, "event_time_local"], state[val], y[val], preds_val,
        [("v3_flip_sentinel", "v3_flip_base"), ("v3_flip_sentinel", "old_locked_histgb"),
         ("v3_flip_base", "old_locked_histgb")],
        n_resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED,
    )
    cmp_ = boot["comparisons"]["v3_flip_sentinel_minus_v3_flip_base"]
    s_row = metrics.set_index("model").loc["v3_flip_sentinel"]
    b_row = metrics.set_index("model").loc["v3_flip_base"]
    decision = sentinel_adopt_decision(
        sentinel_val_f1=fits["sentinel"]["val_f1"],
        base_switch_accuracy=float(b_row["switch_accuracy"]),
        sentinel_switch_accuracy=float(s_row["switch_accuracy"]),
        delta_switch_ci=cmp_["switch_accuracy"]["ci"],
        old_val_f1=old_val_f1,
    )
    _log(f"H2 decision (SENTINEL_ADOPT_RULE): {decision['decision']}", t0)

    # Grouped permutation on validation for both fits (all validation hours: the variant has no zone).
    imp_frames = []
    for name in ("base", "sentinel"):
        fit = fits[name]
        s_val, y_val = state[val], y[val]
        sw_val = switch_label(s_val, y_val)
        x_val = x.loc[val, cols[name]].reset_index(drop=True)
        up, dn = fit["up"], fit["down"]
        tu, td = fit["tau_up"], fit["tau_down"]
        up_rows, dn_rows = s_val == 0, s_val == 1

        def flip_switch_f1(xp, up=up, dn=dn, tu=tu, td=td, s_val=s_val, y_val=y_val):
            p = switch_proba(up, dn, xp, s_val)
            return fs.switch_breakdown(s_val, y_val, combine(s_val, p, tu, td))["switch_f1"]

        def flip_ap(xp, up=up, dn=dn, s_val=s_val, sw_val=sw_val):
            from sklearn.metrics import average_precision_score
            return average_precision_score(sw_val, switch_proba(up, dn, xp, s_val))

        def side_ap(xp, model, rows_, target):
            from sklearn.metrics import average_precision_score
            return average_precision_score(target, positive_proba(model, xp))

        groups = group_columns(cols[name])
        specs = [
            ("switch F1 (ŷ≠s_t vs y≠s_t)", flip_switch_f1, x_val, s_val),
            ("switch average precision", flip_ap, x_val, s_val),
            ("up switch average precision", lambda xp, m=up, t=sw_val[up_rows]: side_ap(xp, m, None, t),
             x_val.loc[up_rows].reset_index(drop=True), None),
            ("down switch average precision", lambda xp, m=dn, t=sw_val[dn_rows]: side_ap(xp, m, None, t),
             x_val.loc[dn_rows].reset_index(drop=True), None),
        ]
        for metric, fn, xx, strata in specs:
            _log(f"H2 importance [{name}] {metric}", t0)
            imp = grouped_permutation_importance(fn, xx, groups, n_repeats=PERMUTATION_REPEATS,
                                                 seed=PERMUTATION_SEED, strata=strata)
            imp.insert(0, "metric", metric)
            imp.insert(0, "feature_set", name)
            imp["group_slug"] = imp["group"].map(GROUP_SLUG)
            imp["share_of_positive_drop"] = importance_shares(imp.set_index("group")["drop_mean"]).to_numpy()
            imp_frames.append(imp)
    importance = pd.concat(imp_frames, ignore_index=True)
    importance.to_csv(FLIP_OUT / "importance_groups_val.csv", index=False)

    FLIP_CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    from src.classification.flip import build_bundle, save_flip_bundle
    cand = build_bundle(
        family=MAIN_FAMILY, up_model=fits["sentinel"]["up"], down_model=fits["sentinel"]["down"],
        tau_up=fits["sentinel"]["tau_up"], tau_down=fits["sentinel"]["tau_down"],
        feature_cols=cols["sentinel"], variant=SENTINEL_ABLATION_VARIANT, zone=None, switch_weight=None,
        extra={"feature_set": "sentinel", "sentinel_rings": list(SENTINEL_RINGS),
               "north_wind_threshold_m_s": SENTINEL_NORTH_WIND_THRESHOLD_M_S, "tau_rule": TAU_RULE,
               "status": "candidate from the round-2 ablation; not the deployed model", "caveat": CAVEAT},
    )
    save_flip_bundle(cand, FLIP_CANDIDATE_DIR / "flip_bundle.joblib")

    report = {
        "created_at": _utc_now(),
        "task": "H2 t+1 flip model, base vs +sentinel (validation only)",
        "variant": SENTINEL_ABLATION_VARIANT,
        "family": MAIN_FAMILY,
        "rule": SENTINEL_ADOPT_RULE,
        "tau_rule": TAU_RULE,
        "f1_margin": F1_NON_INFERIORITY,
        "old_locked_val_f1": old_val_f1,
        "h3a_choices": h3a,
        "n_sentinel_features": len(SENTINEL_FEATURES),
        "n_features": {k: len(v) for k, v in cols.items()},
        "sentinel_coverage": coverage,
        "base_reproduction": repro,
        "val": {k: metrics.set_index("model").loc[k].to_dict() for k in preds_val},
        "val_bootstrap": boot,
        "decision": decision,
        "test_read": False,
        "caveat": CAVEAT,
    }
    _write_json(FLIP_OUT / "val_decision.json", report)
    _log("H2 val stage done", t0)
    return report


def flip_test(t0: float) -> None:
    dec = _read_json(FLIP_OUT / "val_decision.json")
    if dec["decision"]["decision"] != "ADOPT_SENTINEL":
        _log("H2: decision is KEEP_BASE — test is not read for +sentinel", t0)
        return
    target = FLIP_OUT / "test_bootstrap.json"
    if target.exists():
        raise SystemExit(f"{target} exists: test was already scored once for +sentinel")
    raise SystemExit("H2 ADOPT_SENTINEL: the test/deploy step is not implemented in this script yet")


# ==========================================================================
# H3b — episode end, base vs +sentinel (NW points)
# ==========================================================================
def ee_rows_with_sentinel(t0: float) -> pd.DataFrame:
    if not EE_CACHE.is_file():
        raise SystemExit(f"{EE_CACHE} missing — run scripts/run_episode_end.py --stage fit first")
    rows = pd.read_parquet(EE_CACHE)
    rows = rows.drop(columns=[c for c in rows.columns if c.startswith("rg_")])  # cache of a +sentinel fit
    regional, beijing = load_sentinel_sources()
    rows = ee.add_sentinel_nw_features(rows, regional, beijing)
    _log(f"H3b: {len(rows)} rows, {len(ee.SENTINEL_FEATURE_COLS)} NW sentinel columns joined at hour t", t0)
    return rows


def ee_predict(models, df: pd.DataFrame, cols) -> dict[str, np.ndarray]:
    knots = ee.predict_cdf(models, df, cols)
    hourly = ee.interpolate_cdf(knots)
    return {"p_knots": knots, "hourly": hourly, **ee.summarize_cdf(hourly)}


def ee_km_predict(km, df: pd.DataFrame) -> dict[str, np.ndarray]:
    hourly = ee.km_cdf(km, df["episode_season"], df["hours_so_far"], range(1, ee.MAX_HORIZON + 1))
    return {"p_knots": ee.knots_from_hourly(hourly), "hourly": hourly, **ee.summarize_cdf(hourly)}


def ee_val(t0: float) -> dict[str, Any]:
    h3a = check_h3a_choices()
    EE_OUT.mkdir(parents=True, exist_ok=True)
    rows = ee_rows_with_sentinel(t0)
    train = rows.loc[rows["split"] == "train"].reset_index(drop=True)
    val = rows.loc[rows["split"] == "val"].reset_index(drop=True)
    deployed = joblib.load(EE_BUNDLE)
    g = ee.censoring_curve(train)
    if not np.allclose(g, deployed["censoring_curve"]):
        raise SystemExit("censoring curve differs from the deployed bundle; the rows cache is not the one it was fit on")
    cols = {"base": list(ee.feature_cols_for("base")), "sentinel": list(ee.feature_cols_for("sentinel"))}
    models = {}
    for name in ("base", "sentinel"):
        _log(f"H3b: fit HistGB per horizon [{name}] ({len(cols[name])} columns)", t0)
        models[name] = ee.fit_horizon_models(train, g, cols[name])
    preds = {"histgb_base": ee_predict(models["base"], val, cols["base"]),
             "histgb_sentinel": ee_predict(models["sentinel"], val, cols["sentinel"]),
             "km": ee_km_predict(deployed["km"], val)}
    dep = ee.predict_cdf(deployed["histgb"], val)
    repro = {"max_abs_p_knots_diff_vs_deployed_val": float(np.max(np.abs(dep - preds["histgb_base"]["p_knots"])))}
    repro["matches_deployed"] = bool(repro["max_abs_p_knots_diff_vs_deployed_val"] < 1e-9)
    if not repro["matches_deployed"]:
        _write_json(EE_OUT / "val_reproduction_failed.json", repro)
        raise SystemExit("base refit does not reproduce the deployed episode-end model on validation; stop")
    _log("H3b: base refit reproduces the deployed model on validation", t0)
    station = ee.score_table(val, preds, g, "episode_id", baseline="histgb_base")
    city = ee.score_table(val, preds, g, "city_episode_id", baseline="histgb_base")
    decision = ee.sentinel_adopt_decision(station["differences"]["histgb_sentinel_minus_histgb_base"]["brier_mean"]["ci"])
    _log(f"H3b decision (SENTINEL_ADOPT_RULE): {decision['decision']}", t0)

    imp_frames = []
    for name in ("base", "sentinel"):
        x_val = ee.feature_frame(val, cols[name])
        m = models[name]

        def score_fn(x, m=m, c=cols[name]):
            knots = ee.predict_cdf(m, x, c)
            w = ee.unit_weights(val["episode_id"])
            ev, th = val["event"].to_numpy(), val["time_h"].to_numpy()
            vals = [(w * ee.brier_terms(knots[:, ee.HORIZONS.index(h)], ev, th, h, g)).sum() / w.sum()
                    for h in ee.BRIER_HORIZONS]
            return -float(np.mean(vals))

        _log(f"H3b importance [{name}]", t0)
        groups = {k: list(v) for k, v in ee.feature_groups_for(name).items()}
        imp = grouped_permutation_importance(score_fn, x_val, groups, n_repeats=PERMUTATION_REPEATS, seed=PERMUTATION_SEED)
        imp.insert(0, "feature_set", name)
        imp["share"] = importance_shares(imp.set_index("group")["drop_mean"]).to_numpy()
        imp["group_vi"] = imp["group"].map(ee.GROUP_NAME_VI)
        imp["score"] = "minus mean IPCW Brier at 6/12/24 h (validation, each station episode weight 1)"
        imp_frames.append(imp)
    importance = pd.concat(imp_frames, ignore_index=True)
    importance.to_csv(EE_OUT / "importance_groups_val.csv", index=False)

    EE_CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model_version": ee.MODEL_VERSION, "feature_set": "sentinel", "feature_cols": cols["sentinel"],
                 "feature_groups": {k: list(v) for k, v in ee.feature_groups_for("sentinel").items()},
                 "histgb": models["sentinel"], "km": deployed["km"], "censoring_curve": g, "horizons": list(ee.HORIZONS),
                 "status": "candidate from the round-2 ablation; not the deployed model", "caveat": CAVEAT,
                 "created_at": _utc_now()}, EE_CANDIDATE_DIR / "bundle.joblib", compress=3)

    report = {
        "created_at": _utc_now(),
        "task": "H3b episode end, HistGB base vs +NW sentinel (validation only)",
        "rule": ee.SENTINEL_ADOPT_RULE,
        "h3a_choices": h3a,
        "sentinel_columns": list(ee.SENTINEL_FEATURE_COLS),
        "sentinel_points": {"near": "zjk (Zhangjiakou)", "far": "eh (Erenhot)"},
        "n_features": {k: len(v) for k, v in cols.items()},
        "sentinel_cell_nan_share_val": float(val.loc[:, list(ee.SENTINEL_FEATURE_COLS)].isna().to_numpy().mean()),
        "base_reproduction": repro,
        "val_station": station,
        "val_city": city,
        "decision": decision,
        "test_read": False,
        "caveat": CAVEAT,
    }
    _write_json(EE_OUT / "val_decision.json", report)
    _log("H3b val stage done", t0)
    return report


SENSITIVITY_LAGS_H: tuple[int, ...] = (1, 3, 6, 12)  # 12 h: ERA5 at t−12 is informed by observations ≤ t only


def ee_lag_sensitivity(t0: float) -> dict[str, Any]:
    """Validation only, not part of the decision: the same +sentinel fit with the sentinel
    and Beijing series read k hours earlier (features at t from hours ≤ t − k).

    Asks how much of the gain survives if the reanalysis value at t carried a few hours
    of look-ahead (ERA5 12-hour assimilation window; UCI vs ERA5 time stamps).
    """
    EE_OUT.mkdir(parents=True, exist_ok=True)
    base_rows = pd.read_parquet(EE_CACHE)
    base_rows = base_rows.drop(columns=[c for c in base_rows.columns if c.startswith("rg_")])
    regional, beijing = load_sentinel_sources()
    train_mask = (base_rows["split"] == "train").to_numpy()
    val_mask = (base_rows["split"] == "val").to_numpy()
    g = ee.censoring_curve(base_rows.loc[train_mask].reset_index(drop=True))
    cols = list(ee.feature_cols_for("sentinel"))
    dec = _read_json(EE_OUT / "val_decision.json")
    out = {"created_at": _utc_now(), "note": ee_lag_sensitivity.__doc__.strip(),
           "lag_0_from_val_decision": dec["val_station"]["models"]["histgb_sentinel"]["brier_mean"]["point"],
           "base_val_brier_mean": dec["val_station"]["models"]["histgb_base"]["brier_mean"]["point"], "lags": {}}
    for k in SENSITIVITY_LAGS_H:
        reg = regional.copy()
        reg["event_time_local"] = reg["event_time_local"] + pd.Timedelta(hours=k)
        bj = beijing.copy()
        bj["event_time_local"] = pd.to_datetime(bj["event_time_local"]) + pd.Timedelta(hours=k)
        rows = ee.add_sentinel_nw_features(base_rows, reg, bj)
        train = rows.loc[train_mask].reset_index(drop=True)
        val = rows.loc[val_mask].reset_index(drop=True)
        _log(f"H3b sensitivity: sentinel read {k} h earlier — fit", t0)
        models = ee.fit_horizon_models(train, g, cols)
        sc = ee.point_scores(val, ee_predict(models, val, cols), g, "episode_id")
        sc_city = ee.point_scores(val, ee_predict(models, val, cols), g, "city_episode_id")
        out["lags"][str(k)] = {"val_station": sc, "val_city": sc_city}
        _log(f"  lag {k} h: val station Brier mean {sc['brier_mean']:.4f}, C-index {sc['c_index']:.3f}", t0)
    _write_json(EE_OUT / "val_lag_sensitivity.json", out)
    return out


def time_alignment_check(t0: float) -> dict[str, Any]:
    """Correlation of hourly changes: ERA5 Beijing-centre temperature (control point bjc) shifted by
    k hours vs the UCI station-mean temperature. Lag −1 = ERA5 value from one hour later."""
    regional, beijing = load_sentinel_sources()
    era5 = regional.loc[regional["point_code"] == "bjc"].set_index("event_time_local")["temperature_2m"]
    uci = beijing.set_index("event_time_local")["bj_temperature_c"]
    out = {}
    for k in range(-4, 5):
        j = pd.concat([era5.shift(k), uci], axis=1).dropna().diff().dropna()
        out[str(k)] = float(j.corr().iloc[0, 1])
    res = {"created_at": _utc_now(), "note": time_alignment_check.__doc__.strip(),
           "corr_of_hourly_change_by_lag": out, "best_lag": max(out, key=out.get)}
    _write_json(REGIONAL / "time_alignment_check.json", res)
    _log(f"time alignment: {out}", t0)
    return res


def ee_test(t0: float) -> None:
    dec = _read_json(EE_OUT / "val_decision.json")
    if dec["decision"]["decision"] != "ADOPT_SENTINEL":
        _log("H3b: decision is KEEP_BASE — test is not read for +sentinel", t0)
        return
    target = EE_OUT / "test_scores.json"
    if target.exists():
        raise SystemExit(f"{target} exists: test was already scored once for +sentinel")
    rows = ee_rows_with_sentinel(t0)
    test = rows.loc[rows["split"] == "test"].reset_index(drop=True)
    deployed = joblib.load(EE_BUNDLE)
    cand = joblib.load(EE_CANDIDATE_DIR / "bundle.joblib")
    g = deployed["censoring_curve"]
    if not np.allclose(g, cand["censoring_curve"]):
        raise SystemExit("candidate and deployed censoring curves differ")
    _log(f"H3b: score test once — {len(test)} rows, +sentinel vs current HistGB vs KM", t0)
    preds = {"histgb_sentinel": ee_predict(cand["histgb"], test, cand["feature_cols"]),
             "histgb_base": ee_predict(deployed["histgb"], test, list(ee.FEATURE_COLS)),
             "km": ee_km_predict(deployed["km"], test)}
    res: dict[str, Any] = {"created_at": _utc_now(), "rule": ee.SENTINEL_ADOPT_RULE,
                           "val_decision": dec["decision"], "caveat": CAVEAT,
                           "note": "Test 2016 H2 read once for the +sentinel episode-end model. Same resamples "
                                   "(seed, units) for both baselines, so the two comparison blocks are paired."}
    for unit, level in (("episode_id", "station"), ("city_episode_id", "city")):
        vs_km = ee.score_table(test, preds, g, unit, baseline="km")
        vs_cur = ee.score_table(test, preds, g, unit, baseline="histgb_base")
        res[level] = {"models": vs_km["models"], "n_units": vs_km["n_units"], "n_rows": vs_km["n_rows"],
                      "n_rows_end_observed": vs_km["n_rows_end_observed"],
                      "differences_vs_km": vs_km["differences"],
                      "differences_vs_current": vs_cur["differences"]}
    s = res["station"]["differences_vs_km"]["histgb_sentinel_minus_km"]["brier_mean"]["ci"]
    c = res["city"]["differences_vs_km"]["histgb_sentinel_minus_km"]["brier_mean"]["ci"]
    res["verdict_vs_km"] = ("MODEL_WORSE" if (s[0] > 0 or c[0] > 0)
                            else "MODEL_BETTER" if (s[1] < 0 and c[1] < 0) else "NO_CLEAR_GAIN")
    res["verdict_rule_vs_km"] = "same as scripts/run_episode_end.py VERDICT_RULE"
    _write_json(target, res)
    _log(f"H3b test scored once; verdict vs KM {res['verdict_vs_km']}", t0)


# ==========================================================================
# Summary
# ==========================================================================
def summary(t0: float) -> None:
    out_rows: list[dict[str, Any]] = []
    f = FLIP_OUT / "val_decision.json"
    if f.is_file():
        d = _read_json(f)
        b, s = d["val"]["v3_flip_base"], d["val"]["v3_flip_sentinel"]
        cmp_ = d["val_bootstrap"]["comparisons"]["v3_flip_sentinel_minus_v3_flip_base"]
        for metric, label in (("switch_accuracy", "switch-hour accuracy, all"),
                              ("switch_up_accuracy", "switch-hour accuracy, up"),
                              ("switch_down_accuracy", "switch-hour accuracy, down"),
                              ("f1", "F1"), ("false_alarms", "false alarms"),
                              ("onsets_detected", "onsets detected")):
            ci = cmp_[metric]["ci"]
            out_rows.append({"task": "H2 flip t+1 (p1_nozone)", "horizon_or_metric": f"h=1 · {label}",
                             "base": b[metric], "sentinel": s[metric], "delta": s[metric] - b[metric],
                             "ci_lo": ci[0], "ci_hi": ci[1], "ci_method": "paired day-block bootstrap, 1000",
                             "split": "val", "decision": d["decision"]["decision"]})
        for metric, label in (("switch_ap_up", "switch AP, up"), ("switch_ap_down", "switch AP, down")):
            out_rows.append({"task": "H2 flip t+1 (p1_nozone)", "horizon_or_metric": f"h=1 · {label}",
                             "base": b[metric], "sentinel": s[metric], "delta": s[metric] - b[metric],
                             "ci_lo": None, "ci_hi": None, "ci_method": "none (point)", "split": "val",
                             "decision": d["decision"]["decision"]})
    f = EE_OUT / "val_decision.json"
    if f.is_file():
        d = _read_json(f)
        for level, block in (("station episodes", d["val_station"]), ("city-wide episodes", d["val_city"])):
            diff = block["differences"]["histgb_sentinel_minus_histgb_base"]
            for metric in ("brier_6h", "brier_12h", "brier_24h", "brier_mean", "c_index", "median_abs_error_h", "within_3h"):
                b = block["models"]["histgb_base"][metric]["point"]
                s = block["models"]["histgb_sentinel"][metric]["point"]
                out_rows.append({"task": f"H3b episode end ({level})", "horizon_or_metric": metric,
                                 "base": b, "sentinel": s, "delta": diff[metric]["point"],
                                 "ci_lo": diff[metric]["ci"][0], "ci_hi": diff[metric]["ci"][1],
                                 "ci_method": "episode bootstrap, 1000", "split": "val",
                                 "decision": d["decision"]["decision"]})
    f = EE_OUT / "test_scores.json"
    if f.is_file():
        d = _read_json(f)
        for level, label in (("station", "station episodes"), ("city", "city-wide episodes")):
            block = d[level]
            for metric in ("brier_6h", "brier_12h", "brier_24h", "brier_mean", "c_index", "median_abs_error_h", "within_3h"):
                b = block["models"]["histgb_base"][metric]["point"]
                s = block["models"]["histgb_sentinel"][metric]["point"]
                diff = block["differences_vs_current"]["histgb_sentinel_minus_histgb_base"][metric]
                out_rows.append({"task": f"H3b episode end ({label})", "horizon_or_metric": metric,
                                 "base": b, "sentinel": s, "delta": diff["point"],
                                 "ci_lo": diff["ci"][0], "ci_hi": diff["ci"][1],
                                 "ci_method": "episode bootstrap, 1000", "split": "test",
                                 "decision": "ADOPT_SENTINEL (test read once)"})
    sens = EE_OUT / "val_lag_sensitivity.json"
    if sens.is_file():
        d = _read_json(sens)
        for k, v in d["lags"].items():
            out_rows.append({"task": "H3b episode end (station episodes), sensitivity", "horizon_or_metric":
                             f"brier_mean, sentinel read {k} h earlier", "base": d["base_val_brier_mean"],
                             "sentinel": v["val_station"]["brier_mean"],
                             "delta": v["val_station"]["brier_mean"] - d["base_val_brier_mean"],
                             "ci_lo": None, "ci_hi": None, "ci_method": "none (point)", "split": "val",
                             "decision": "not used for the decision"})
    df = pd.DataFrame(out_rows)
    # The H3 ablation (scripts/run_sentinel_ablation_h3.py) appends its own rows to the same file;
    # keep any row this script does not own instead of rewriting the file from scratch.
    target = REGIONAL / "ablation_downstream.csv"
    if target.is_file():
        old = pd.read_csv(target)
        if "task" in old.columns:
            mine = old["task"].astype(str).str.startswith(("H2 flip", "H3b episode end"))
            df = pd.concat([df, old.loc[~mine]], ignore_index=True)
    df.to_csv(target, index=False)
    _log(f"wrote {REGIONAL / 'ablation_downstream.csv'} ({len(df)} rows)", t0)
    write_round2_note(t0)


ROUND2_MARK = "## Round 2"


def _ci_pp(e):
    return f"{100 * e['point']:+.1f} [{100 * e['ci'][0]:+.1f}, {100 * e['ci'][1]:+.1f}]"


def _ci_num(e, nd=4):
    return f"{e['point']:+.{nd}f} [{e['ci'][0]:+.{nd}f}, {e['ci'][1]:+.{nd}f}]"


def write_round2_note(t0: float) -> None:
    """Append (or replace) the Round 2 section of artifacts/regional/decision_note.md from the JSON files."""
    h2 = _read_json(FLIP_OUT / "val_decision.json")
    h3b = _read_json(EE_OUT / "val_decision.json")
    test = _read_json(EE_OUT / "test_scores.json") if (EE_OUT / "test_scores.json").is_file() else None
    sens = _read_json(EE_OUT / "val_lag_sensitivity.json") if (EE_OUT / "val_lag_sensitivity.json").is_file() else None
    align = _read_json(REGIONAL / "time_alignment_check.json") if (REGIONAL / "time_alignment_check.json").is_file() else None
    imp2 = pd.read_csv(FLIP_OUT / "importance_groups_val.csv")
    imp3 = pd.read_csv(EE_OUT / "importance_groups_val.csv")
    L: list[str] = [f"{ROUND2_MARK}: the group inside H2 (t+1 flip) and H3b (episode end)\n"]
    L.append("Script `scripts/run_sentinel_downstream.py`; full table `ablation_downstream.csv`; decisions in "
             "`artifacts/classification_v3/flip/sentinel_ablation/val_decision.json` and "
             "`artifacts/classification_v3/episode_end/sentinel_ablation/val_decision.json`. Both rings and the "
             "2.0 m/s north-wind threshold as decided above. Each rule was written in code before its +sentinel "
             "model was scored on validation. H3 (multi-horizon) is not in this round.\n")
    # H2
    b, s = h2["val"]["v3_flip_base"], h2["val"]["v3_flip_sentinel"]
    c = h2["val_bootstrap"]["comparisons"]["v3_flip_sentinel_minus_v3_flip_base"]
    L.append(f"**H2, t+1 flip model (p1_nozone, {h2['n_features']['base']} → {h2['n_features']['sentinel']} columns): "
             f"{h2['decision']['decision']}.** Rule `flip.SENTINEL_ADOPT_RULE`: F1 guard as in VARIANT_RULE, higher "
             "validation switch-hour accuracy, and the day-block CI of the gain above 0. Validation 2016 H1, "
             "Δ = +sentinel − base with 95% paired day-block CI:\n")
    L.append("| Metric | base (deployed v3_flip) | +sentinel | Δ |")
    L.append("|---|---:|---:|---:|")
    for m, label in (("switch_accuracy", "Switch-hour accuracy, all (%)"), ("switch_up_accuracy", "… up (%)"),
                     ("switch_down_accuracy", "… down (%)")):
        L.append(f"| {label} | {100 * b[m]:.1f} | {100 * s[m]:.1f} | {_ci_pp(c[m])} pts |")
    L.append(f"| F1 | {b['f1']:.4f} | {s['f1']:.4f} | {_ci_num(c['f1'])} |")
    L.append(f"| False alarms | {b['false_alarms']:.0f} | {s['false_alarms']:.0f} | "
             f"{c['false_alarms']['point']:+.0f} [{c['false_alarms']['ci'][0]:+.0f}, {c['false_alarms']['ci'][1]:+.0f}] |")
    L.append(f"| τ_up / τ_down | {b['tau_up']:.2f} / {b['tau_down']:.2f} | {s['tau_up']:.2f} / {s['tau_down']:.2f} | |")
    L.append(f"| Switch AP up / down (no CI) | {b['switch_ap_up']:.3f} / {b['switch_ap_down']:.3f} | "
             f"{s['switch_ap_up']:.3f} / {s['switch_ap_down']:.3f} | |")
    L.append("")
    sh = imp2[(imp2["feature_set"] == "sentinel") & (imp2["metric"].str.startswith("switch F1"))].set_index("group_slug")
    L.append(f"The F1 guard holds (old locked validation F1 {h2['old_locked_val_f1']:.4f}), but switch-hour accuracy "
             "falls, almost all on the down side. The threshold-free AP moves the same way on the down side and "
             "slightly up on the up side, so this is not only a τ effect. Test was **not** read for +sentinel; the "
             "deployed v3_flip, its bundle and `predictions_v3_flip.parquet` are unchanged; H2 has still touched "
             f"test twice. In the +sentinel model the group takes {100 * sh.loc['sentinel', 'share_of_positive_drop']:.1f}% "
             "of the switch-F1 permutation importance (validation), mostly at the expense of neighbours/upwind "
             f"({100 * sh.loc['neighbours_upwind', 'share_of_positive_drop']:.1f}%) and weather "
             f"({100 * sh.loc['weather', 'share_of_positive_drop']:.1f}%) — it is used, it just does not help at one "
             "hour (`flip/sentinel_ablation/importance_groups_val.csv`).\n")
    # H3b
    d = h3b["val_station"]["differences"]["histgb_sentinel_minus_histgb_base"]
    dc = h3b["val_city"]["differences"]["histgb_sentinel_minus_histgb_base"]
    vb, vs = h3b["val_station"]["models"]["histgb_base"], h3b["val_station"]["models"]["histgb_sentinel"]
    L.append(f"**H3b, episode end (HistGB, + {len(h3b['sentinel_columns'])} north-west columns: Zhangjiakou, "
             f"Erenhot, NW − Beijing, north-wind flag): {h3b['decision']['decision']}.** Rule "
             "`episode_end.SENTINEL_ADOPT_RULE`: the station-episode CI of Δ mean IPCW Brier (6/12/24 h) entirely "
             "below 0 on validation. 95% episode-bootstrap CI:\n")
    L.append("| Split | Level | Brier mean base → +sentinel, Δ | C-index Δ | Median abs. error (h) Δ |")
    L.append("|---|---|---|---|---|")
    L.append(f"| val | station ({h3b['val_station']['n_units']} ep.) | {vb['brier_mean']['point']:.4f} → "
             f"{vs['brier_mean']['point']:.4f}, {_ci_num(d['brier_mean'])} | {_ci_num(d['c_index'], 3)} | "
             f"{_ci_num(d['median_abs_error_h'], 1)} |")
    L.append(f"| val | city-wide ({h3b['val_city']['n_units']} ep.) | "
             f"{h3b['val_city']['models']['histgb_base']['brier_mean']['point']:.4f} → "
             f"{h3b['val_city']['models']['histgb_sentinel']['brier_mean']['point']:.4f}, {_ci_num(dc['brier_mean'])} | "
             f"{_ci_num(dc['c_index'], 3)} | {_ci_num(dc['median_abs_error_h'], 1)} |")
    if test:
        for lvl, label in (("station", "station"), ("city", "city-wide")):
            blk = test[lvl]
            dd = blk["differences_vs_current"]["histgb_sentinel_minus_histgb_base"]
            L.append(f"| test (once) | {label} ({blk['n_units']} ep.) | "
                     f"{blk['models']['histgb_base']['brier_mean']['point']:.4f} → "
                     f"{blk['models']['histgb_sentinel']['brier_mean']['point']:.4f}, {_ci_num(dd['brier_mean'])} | "
                     f"{_ci_num(dd['c_index'], 3)} | {_ci_num(dd['median_abs_error_h'], 1)} |")
        km = test["station"]["differences_vs_km"]["histgb_sentinel_minus_km"]["brier_mean"]
        kmc = test["city"]["differences_vs_km"]["histgb_sentinel_minus_km"]["brier_mean"]
        L.append("")
        L.append(f"Against Kaplan–Meier on test, +sentinel Δ mean Brier is {_ci_num(km)} (station) and {_ci_num(kmc)} "
                 f"(city-wide): verdict {test['verdict_vs_km']} under the round-1 rule. The test gain over the "
                 "round-1 model is well below the validation gain, and on city-wide episodes its interval includes "
                 "0. The deployed episode-end model is now the +sentinel one (see "
                 "`artifacts/classification_v3/episode_end/decision_note.md`).")
    L.append("")
    sh3 = imp3[imp3["feature_set"] == "sentinel"].set_index("group")["share"]
    sh3b = imp3[imp3["feature_set"] == "base"].set_index("group")["share"]
    L.append(f"Importance (validation, grouped permutation on mean Brier): with the group, the north-west sentinels "
             f"lead with {100 * sh3['sentinel_nw']:.1f}%, then neighbours/upwind {100 * sh3['neighbours_upwind']:.1f}% "
             f"(was {100 * sh3b['neighbours_upwind']:.1f}%), level {100 * sh3['level']:.1f}%, station wind "
             f"{100 * sh3['wind']:.1f}% (was {100 * sh3b['wind']:.1f}%).\n")
    if sens:
        L.append("Look-ahead sensitivity (validation only, not used for the decision): the same +sentinel fit with "
                 "sentinel and Beijing series read k hours earlier. Val station mean Brier, base "
                 f"{sens['base_val_brier_mean']:.4f}; +sentinel at t {sens['lag_0_from_val_decision']:.4f}; "
                 + "; ".join(f"{k} h earlier {v['val_station']['brier_mean']:.4f}" for k, v in sens["lags"].items())
                 + ".")
        if "12" in sens["lags"]:
            g0 = sens["base_val_brier_mean"] - sens["lag_0_from_val_decision"]
            g12 = sens["base_val_brier_mean"] - sens["lags"]["12"]["val_station"]["brier_mean"]
            L.append(f"Read 12 h earlier, every ERA5 value used at t comes from an analysis window that closed by t, "
                     f"and {g12 / g0:.0%} of the validation gain remains. So the gain is not only reanalysis "
                     "look-ahead, but the part above that is not available in real time.")
        L.append("")
    L.append("**Caveat (both tasks).** " + CAVEAT + (
        f" Time stamps (`time_alignment_check.json`): the hourly change of ERA5 temperature at the Beijing centre "
        f"correlates with the UCI station mean {align['corr_of_hourly_change_by_lag']['-1']:.3f} when ERA5 is taken "
        f"1 h later, {align['corr_of_hourly_change_by_lag']['0']:.3f} at the same hour, "
        f"{align['corr_of_hourly_change_by_lag']['1']:.3f} 1 h earlier: the ERA5 stamp may lead by up to about half "
        "an hour." if align else "") + " Episode end is the task most exposed: it ends when a front arrives.\n")
    note = REGIONAL / "decision_note.md"
    text = note.read_text(encoding="utf-8")
    if ROUND2_MARK in text:
        text = text[: text.index(ROUND2_MARK)].rstrip() + "\n"
    note.write_text(text.rstrip() + "\n\n" + "\n".join(L), encoding="utf-8")
    _log(f"Round 2 section written to {note}", t0)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--task", choices=("h2", "h3b", "all"), default="all")
    p.add_argument("--stage", choices=("val", "test", "summary", "sensitivity", "alignment"), required=True,
                   help="sensitivity = H3b only, validation only: sentinel read 1/3/6 h earlier")
    args = p.parse_args()
    t0 = time.time()
    tasks = ("h2", "h3b") if args.task == "all" else (args.task,)
    if args.stage == "summary":
        summary(t0)
        return
    if args.stage == "sensitivity":
        time_alignment_check(t0)
        ee_lag_sensitivity(t0)
        return
    if args.stage == "alignment":
        time_alignment_check(t0)
        return
    for task in tasks:
        if args.stage == "val":
            (flip_val if task == "h2" else ee_val)(t0)
        else:
            (flip_test if task == "h2" else ee_test)(t0)
    _log("done", t0)


if __name__ == "__main__":
    main()
