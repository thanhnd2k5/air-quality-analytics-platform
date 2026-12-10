#!/usr/bin/env python3
"""H3a standalone ablation on val: does the sentinel group help PM2.5(t+h) ≥ 115?

Rows: the published feature matrix, train and val only. Test (2016 H2) is
dropped before anything is fitted or scored; its numbers come later inside
H2/H3/H3b. Labels stay inside their split (rows_inside_split).

Steps:
1. Pick the strong-north-wind threshold on val (rule in src/regional/constants.py).
2. For h in {6, 12, 24}: fit a light HistGB on train with
   base (FEATURE_COLS_V2), base+near, base+far, base+near+far; score on val.
3. Paired day-block bootstrap of the val gain in average precision.
4. Far-ring keep/drop by the pre-registered rule.

Outputs in artifacts/regional/: ablation_by_horizon.csv, ablation_deltas.csv,
north_wind_threshold.csv, ablation_report.json.

Example:
    .venv\\Scripts\\python.exe scripts/run_regional_ablation.py
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, brier_score_loss, f1_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification.block_bootstrap import (  # noqa: E402
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    day_codes,
    percentile_ci,
    resample_weights,
)
from src.classification.constants import ALERT_TARGET_COL, RANDOM_STATE  # noqa: E402
from src.classification.label_window import rows_inside_split  # noqa: E402
from src.classification.target import add_alert_target, observed_pm25_lookup  # noqa: E402
from src.forecasting.constants import FEATURE_COLS_V2, TRAIN_END, VAL_END, VAL_START  # noqa: E402
from src.forecasting.models import HISTGB_CAT_COLS  # noqa: E402
from src.regional.constants import (  # noqa: E402
    CONTROL_POINT,
    ABLATION_ALERT_THRESHOLD,
    ABLATION_HISTGB_PARAMS,
    ABLATION_HORIZONS,
    ABLATION_PRIMARY_METRIC,
    FAR_RING_MIN_HORIZON,
    GROUP_NAME,
    NORTH_WIND_SELECT_HORIZON,
    NORTH_WIND_THRESHOLD_GRID_M_S,
    NW_POINT_BY_RING,
)
from src.regional.features import (  # noqa: E402
    add_control_point_features,
    add_regional_features,
    load_beijing_reference,
    load_regional_weather,
    north_wind_flag,
    regional_feature_columns,
)

OUT = ROOT / "artifacts" / "regional"
MATRIX_PARQUET = ROOT / "artifacts" / "forecasting" / "feature_matrix_v2.parquet"
SPLIT_ENDS = {"train": TRAIN_END, "val": VAL_END}  # test is never scored here

# (rings, with control). The control is ERA5 at the Beijing centre: same source
# and variables as the sentinels, but inside the city.
CONFIGS: dict[str, tuple[tuple[str, ...], bool]] = {
    "base": ((), False),
    "base+near": (("near",), False),
    "base+far": (("far",), False),
    "base+near+far": (("near", "far"), False),
    "base+bjc": ((), True),
    "base+bjc+near+far": (("near", "far"), True),
}
PAIRS = (
    ("base+near", "base"),
    ("base+far", "base"),
    ("base+near+far", "base"),
    ("base+near+far", "base+near"),
    ("base+bjc", "base"),
    ("base+bjc+near+far", "base+bjc"),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_matrix() -> pd.DataFrame:
    df = pd.read_parquet(MATRIX_PARQUET)
    df["event_time_local"] = pd.to_datetime(df["event_time_local"])
    df["target_time_local"] = pd.to_datetime(df["target_time_local"])
    df["split"] = df["split"].astype(str)
    return df


def choose_north_wind_threshold(df: pd.DataFrame, regional: pd.DataFrame) -> tuple[float, pd.DataFrame]:
    """Val only. City-mean PM2.5 ≥ 115 at t; positive = city mean < 115 at t+H."""
    h = NORTH_WIND_SELECT_HORIZON
    lookup = observed_pm25_lookup(df)
    city = lookup.groupby(level="time").mean()
    t = city.index.to_series()
    val_t = t[(t >= pd.Timestamp(VAL_START)) & (t + pd.Timedelta(hours=h) <= pd.Timestamp(VAL_END))]
    now = city.reindex(val_t.index)
    later = city.reindex(val_t.index + pd.Timedelta(hours=h))
    later.index = val_t.index
    keep = now.ge(ABLATION_ALERT_THRESHOLD) & later.notna()
    hours = val_t.index[keep.to_numpy()]
    cleared = (later[keep] < ABLATION_ALERT_THRESHOLD).to_numpy()

    nw = regional[regional["point_code"] == NW_POINT_BY_RING["near"]].set_index("event_time_local")
    nw = nw.reindex(hours)
    rows = []
    for thr in NORTH_WIND_THRESHOLD_GRID_M_S:
        flag = north_wind_flag(nw["wind_speed_10m"], nw["wind_direction_10m"], thr)
        ok = np.isfinite(flag)
        f, c = flag[ok] == 1, cleared[ok]
        tpr = float((f & c).sum() / max(c.sum(), 1))
        fpr = float((f & ~c).sum() / max((~c).sum(), 1))
        rows.append(
            {
                "threshold_m_s": thr,
                "n_polluted_city_hours_val": int(ok.sum()),
                "n_cleared_within_h": int(c.sum()),
                "flag_rate": round(float(f.mean()), 4),
                "tpr": round(tpr, 4),
                "fpr": round(fpr, 4),
                "youden_j": round(tpr - fpr, 4),
            }
        )
    table = pd.DataFrame(rows)
    best = table.sort_values(["youden_j", "threshold_m_s"], ascending=[False, True]).iloc[0]
    return float(best["threshold_m_s"]), table


def _fit_score(frame: pd.DataFrame, cols: list[str]) -> np.ndarray:
    train = frame["split"].eq("train").to_numpy()
    x = frame[cols]
    cat = [cols.index(c) for c in HISTGB_CAT_COLS if c in cols]
    model = HistGradientBoostingClassifier(
        **ABLATION_HISTGB_PARAMS, random_state=RANDOM_STATE, categorical_features=cat
    ).fit(x[train], frame.loc[train, ALERT_TARGET_COL].to_numpy(dtype=int))
    val = frame["split"].eq("val").to_numpy()
    return model.predict_proba(x[val])[:, 1]


def _metrics(y: np.ndarray, p: np.ndarray, state: np.ndarray) -> dict[str, float]:
    pred = (p >= 0.5).astype(int)
    switch = y != state
    return {
        "average_precision": float(average_precision_score(y, p)),
        "roc_auc": float(roc_auc_score(y, p)),
        "brier": float(brier_score_loss(y, p)),
        "f1_at_0_5": float(f1_score(y, pred)),
        "switch_accuracy_at_0_5": float((pred[switch] == y[switch]).mean()) if switch.any() else float("nan"),
        "switch_average_precision": float(average_precision_score(y[switch], p[switch]))
        if switch.any() and 0 < y[switch].sum() < switch.sum()
        else float("nan"),
    }


def _bootstrap_delta_ap(times, y, p_a, p_b) -> tuple[float, float, float]:
    codes, days = day_codes(times)
    weights = resample_weights(len(days), BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED)
    deltas = np.empty(len(weights))
    for i, w_day in enumerate(weights):
        w = w_day[codes].astype(float)
        deltas[i] = average_precision_score(y, p_a, sample_weight=w) - average_precision_score(
            y, p_b, sample_weight=w
        )
    lo, hi = percentile_ci(deltas)
    return lo, hi, float((deltas > 0).mean())


def main() -> int:
    t0 = time.perf_counter()
    OUT.mkdir(parents=True, exist_ok=True)
    matrix = _load_matrix()
    matrix = matrix[matrix["split"].isin(["train", "val"])].reset_index(drop=True)
    regional = load_regional_weather()
    beijing = load_beijing_reference()

    thr, thr_table = choose_north_wind_threshold(matrix, regional)
    thr_table.to_csv(OUT / "north_wind_threshold.csv", index=False)
    print(f"North-wind threshold chosen on val: {thr} m/s")

    feats, group = add_regional_features(
        matrix, regional, beijing=beijing, rings=("near", "far"), north_wind_threshold_m_s=thr
    )
    feats, control_cols = add_control_point_features(feats, regional, CONTROL_POINT.code)
    base_cols = list(FEATURE_COLS_V2)
    ring_cols = {r: list(regional_feature_columns((r,))) for r in ("near", "far")}

    rows: list[dict[str, Any]] = []
    deltas: list[dict[str, Any]] = []
    for h in ABLATION_HORIZONS:
        frame = add_alert_target(feats, horizon=h, threshold=ABLATION_ALERT_THRESHOLD)
        inside = rows_inside_split(frame["event_time_local"], frame["split"], SPLIT_ENDS, label_hours=h)
        frame = frame[inside.to_numpy()].reset_index(drop=True)
        val = frame[frame["split"].eq("val")]
        y = val[ALERT_TARGET_COL].to_numpy(dtype=int)
        state = (val["pm25_ug_m3"].to_numpy(dtype=float) >= ABLATION_ALERT_THRESHOLD).astype(int)
        probs: dict[str, np.ndarray] = {}
        for name, (rings, with_control) in CONFIGS.items():
            cols = base_cols + (control_cols if with_control else []) + [c for r in rings for c in ring_cols[r]]
            ts = time.perf_counter()
            probs[name] = _fit_score(frame, cols)
            m = _metrics(y, probs[name], state)
            rows.append(
                {
                    "horizon_h": h,
                    "config": name,
                    "n_features": len(cols),
                    "n_train": int(frame["split"].eq("train").sum()),
                    "n_val": int(len(val)),
                    "val_positive_rate": round(float(y.mean()), 4),
                    "n_val_switch": int((y != state).sum()),
                    **{k: round(v, 5) for k, v in m.items()},
                    "fit_seconds": round(time.perf_counter() - ts, 1),
                }
            )
            print(f"h={h:>2} {name:<14} AP={m['average_precision']:.4f} AUC={m['roc_auc']:.4f} "
                  f"F1={m['f1_at_0_5']:.4f} ({rows[-1]['fit_seconds']}s)")
        for a, b in PAIRS:
            lo, hi, p_pos = _bootstrap_delta_ap(val["event_time_local"], y, probs[a], probs[b])
            d = average_precision_score(y, probs[a]) - average_precision_score(y, probs[b])
            deltas.append(
                {
                    "horizon_h": h,
                    "comparison": f"{a} vs {b}",
                    "delta_average_precision": round(float(d), 5),
                    "ci95_low": round(lo, 5),
                    "ci95_high": round(hi, 5),
                    "share_resamples_positive": round(p_pos, 4),
                }
            )

    table = pd.DataFrame(rows)
    table.to_csv(OUT / "ablation_by_horizon.csv", index=False)
    dtab = pd.DataFrame(deltas)
    dtab.to_csv(OUT / "ablation_deltas.csv", index=False)

    far = dtab[(dtab["comparison"] == "base+near+far vs base+near") & (dtab["horizon_h"] >= FAR_RING_MIN_HORIZON)]
    far_keep = bool((far["delta_average_precision"] > 0).all() and (far["ci95_low"] > 0).any())
    near = dtab[dtab["comparison"] == "base+near vs base"]
    beyond = dtab[dtab["comparison"] == "base+bjc+near+far vs base+bjc"]
    report = {
        "generated_at": _utc_now(),
        "group": GROUP_NAME,
        "scope": "train fit, val score only; test (2016 H2) not loaded into any fit or metric",
        "label": f"PM2.5(t+h) >= {ABLATION_ALERT_THRESHOLD}, per station, label inside split",
        "horizons": list(ABLATION_HORIZONS),
        "histgb_params": ABLATION_HISTGB_PARAMS,
        "primary_metric": ABLATION_PRIMARY_METRIC,
        "bootstrap": {"unit": "calendar day", "resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "north_wind_threshold_m_s": thr,
        "n_features": {
            "base": len(base_cols),
            "near": len(ring_cols["near"]),
            "far": len(ring_cols["far"]),
            "control_bjc": len(control_cols),
        },
        "far_ring_rule": (
            "keep far ring only if base+near+far beats base+near in val AP at every h >= "
            f"{FAR_RING_MIN_HORIZON} and the 95% day-block CI is above zero at one or more of them"
        ),
        "far_ring_decision": "KEEP_FAR" if far_keep else "DROP_FAR",
        "near_ring_delta_ap_by_h": {int(r.horizon_h): r.delta_average_precision for r in near.itertuples()},
        "sentinels_beyond_beijing_era5_delta_ap_by_h": {
            int(r.horizon_h): r.delta_average_precision for r in beyond.itertuples()
        },
        "control": "base+bjc = base + the same ERA5 columns at the Beijing centre (not part of the group)",
        "run_seconds": round(time.perf_counter() - t0, 1),
    }
    (OUT / "ablation_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(table.to_string(index=False))
    print(dtab.to_string(index=False))
    print(f"Far ring: {report['far_ring_decision']}; {report['run_seconds']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
