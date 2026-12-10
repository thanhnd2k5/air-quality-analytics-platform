"""Evaluation of the quality monitor (plan §3.4).

Detection (on injected test copies): hourly confusion matrix, episode recall
per fault type, detection delay, chance hit rate (the clean run already alarms
inside the same window), collateral alarms at stations without a fault.
False alarms on the clean test half-year: alarm episodes per station-month.

Downstream (labels are always the ORIGINAL clean ``y_alert``; faults corrupt
model inputs only, never the label):
  A  old locked model, corrupted input
  B  old locked model, input with causal alarms substituted by the virtual station
  C  H2 flip model, substituted input (runs only when its bundle exists)
"""

from __future__ import annotations

from typing import Any, Callable

import joblib
import numpy as np
import pandas as pd

from src.classification.metrics import classification_metrics, onset_recall
from src.classification.models import feature_frame
from src.quality import constants as C
from src.quality.detectors import alarm_union, count_episodes
from src.quality.panel import PM25_FEATURE_COLS

ALERT_THRESHOLD = 115.0


# ---------------------------------------------------------------------------
# Detection metrics
# ---------------------------------------------------------------------------


def hourly_confusion(truth: np.ndarray, alarm: np.ndarray, observed: np.ndarray, rows: np.ndarray) -> dict[str, int]:
    sel = observed & rows[:, None]
    t = truth[sel]
    a = alarm[sel]
    return {
        "tp": int((t & a).sum()),
        "fn": int((t & ~a).sum()),
        "fp": int((~t & a).sum()),
        "tn": int((~t & ~a).sum()),
    }


def episode_table(
    episodes: pd.DataFrame,
    masks: dict[str, np.ndarray],
    clean_union: np.ndarray,
    pm_clean: np.ndarray,
    pm_corrupt: np.ndarray,
    *,
    mode: str,
) -> pd.DataFrame:
    """One row per injected fault: detected, delay, first detector, chance hit, materiality."""
    union = alarm_union(masks)
    rows = []
    for ep in episodes.itertuples(index=False):
        j, s, e = int(ep.col), int(ep.start_idx), int(ep.end_idx)
        hit = np.flatnonzero(union[s : e + 1, j])
        detected = len(hit) > 0
        first = int(hit[0]) if detected else None
        first_codes = []
        if detected:
            for code in C.ALARM_CODES:
                if masks[code][s + first, j]:
                    first_codes.append(code)
        gap = np.abs(pm_corrupt[s : e + 1, j] - pm_clean[s : e + 1, j])
        rows.append(
            {
                "replicate": ep.replicate,
                "fault_id": ep.fault_id,
                "fault_type": ep.fault_type,
                "mode": mode,
                "station_key": ep.station_key,
                "start": ep.start,
                "n_hours": ep.n_hours,
                "param": ep.param,
                "material": bool(np.nanmax(gap) >= C.SPIKE_MIN_GAP_UG) if np.isfinite(gap).any() else False,
                "max_abs_change_ug": float(np.nanmax(gap)) if np.isfinite(gap).any() else 0.0,
                "detected": detected,
                "delay_hours": first,
                "first_detectors": "+".join(first_codes),
                "hours_flagged": int(len(hit)),
                "chance_hit_clean": bool(clean_union[s : e + 1, j].any()),
            }
        )
    return pd.DataFrame(rows)


def collateral_alarm_hours(union: np.ndarray, clean_union: np.ndarray, truth: np.ndarray, rows: np.ndarray) -> int:
    """Alarm hours on non-fault station-hours that the clean run did not have."""
    new = union & ~clean_union & ~truth
    return int(new[rows].sum())


def false_alarm_rate(union: np.ndarray, rows: np.ndarray, n_station_months: int) -> dict[str, float]:
    n = count_episodes(union, rows)
    return {
        "alarm_episodes": n,
        "alarm_episodes_per_station_month": n / n_station_months,
        "alarm_hours": int(union[rows].sum()),
    }


# ---------------------------------------------------------------------------
# Downstream alert impact
# ---------------------------------------------------------------------------


def load_old_model() -> dict[str, Any]:
    return joblib.load(C.OLD_MODEL)


def predict_old(bundle: dict[str, Any], rows: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    proba = bundle["estimator"].predict_proba(feature_frame(rows, bundle["feature_cols"]))[:, 1]
    return (proba >= bundle["probability_cutoff"]).astype(int), proba


SWITCH_KEYS = tuple(
    f"switch_{side}_{stat}" for side in ("up", "down", "all") for stat in ("n", "correct", "accuracy")
)


def switch_scores(y: np.ndarray, pred: np.ndarray, pm25_clean_t: np.ndarray) -> dict[str, Any]:
    """Accuracy on switch hours, with the H2 definitions (``flip.switch_breakdown``).

    The state at t comes from the CLEAN reading at t, like onsets, so the set of
    switch hours is the same for corrupted, substituted and clean inputs.
    """
    from src.classification.flip import state_now, switch_breakdown

    pm = np.asarray(pm25_clean_t, dtype=float)
    if np.isnan(pm).any():
        raise ValueError("switch hours need the clean PM2.5(t) on every row")
    sb = switch_breakdown(state_now(pm, ALERT_THRESHOLD), y, pred)
    return {k: sb[k] for k in SWITCH_KEYS}


def alert_scores(y: np.ndarray, pred: np.ndarray, pm25_clean_t: np.ndarray) -> dict[str, Any]:
    """F1 family, onsets and switch-hour accuracy, all on the CLEAN reading at t and the clean label."""
    m = classification_metrics(y, pred)
    on = onset_recall(pm25_clean_t, y, pred, ALERT_THRESHOLD)
    return {
        "n": m["n"], "tp": m["tp"], "fp": m["fp"], "fn": m["fn"], "tn": m["tn"],
        "precision": m["precision"], "recall": m["recall"], "f1": m["f1"],
        "onsets": on["onsets"], "onsets_detected": on["detected"],
        "onsets_per_1000": 1000.0 * on["recall"] if on["onsets"] else float("nan"),
        **switch_scores(y, pred, pm25_clean_t),
    }


def affected_rows(recomputed: pd.DataFrame, clean: pd.DataFrame) -> np.ndarray:
    """Matrix rows where any PM2.5-derived feature differs from the clean one."""
    diff = np.zeros(len(clean), dtype=bool)
    for col in PM25_FEATURE_COLS:
        a = pd.to_numeric(recomputed[col], errors="coerce").to_numpy(dtype=float)
        b = pd.to_numeric(clean[col], errors="coerce").to_numpy(dtype=float)
        diff |= ~((a == b) | (np.isnan(a) & np.isnan(b)))
    return diff


def flip_available() -> bool:
    return C.FLIP_BUNDLE.is_file()


def flip_predictor() -> Callable[[pd.DataFrame], np.ndarray] | None:
    """Return f(rows_with_history) -> pred for H2, or None when the bundle is absent."""
    if not flip_available():
        return None
    from src.classification.flip import add_flip_features, load_flip_bundle, predict_flip

    bundle = load_flip_bundle()
    stations = pd.read_csv(C.STATIONS_CSV)
    wind = pd.read_parquet(C.WIND_PANEL)
    wind["event_time_local"] = pd.to_datetime(wind["event_time_local"])

    def _predict(df: pd.DataFrame) -> np.ndarray:
        feats = add_flip_features(df, stations, wind)
        pred, _ = predict_flip(bundle, feats)
        return np.asarray(pred, dtype=int)

    return _predict


def summarize_replicates(df: pd.DataFrame, group_cols: list[str], value_cols: list[str]) -> pd.DataFrame:
    agg = df.groupby(group_cols, sort=False)[value_cols].agg(["mean", "min", "max"])
    agg.columns = [f"{a}_{b}" for a, b in agg.columns]
    return agg.reset_index()
