"""Core logic for per-group advice and tomorrow's safe hours, on the H3 prediction files.

Nothing here fits a model. Inputs are the per-horizon parquets written by H3
(artifacts/classification_v3/horizons/predictions/hNN.parquet).
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from src.advice.constants import (
    BLOCK_DAYS,
    BOOTSTRAP_REPS,
    BOOTSTRAP_SEED,
    CUT_GRID,
    DECISION_HOUR,
    MIN_OBSERVED_HOURS_IN_SLOT,
    N_LEVELS,
    RULE_MAX_F1,
    RULE_RECALL_FLOOR,
    SCORE_PREFIX,
    SLOT_HOURS,
    Group,
)
from src.classification.block_bootstrap import (
    block_sums,
    percentile_ci,
    ratio,
    resample_weights,
    resampled_sums,
)
from src.classification.multi_horizon import block_ids, pm25_level

# ---------------------------------------------------------------------------
# Scores and truth
# ---------------------------------------------------------------------------


def unsafe_score(frame: pd.DataFrame, unsafe_min_level: int, variant: str) -> np.ndarray:
    """P(unsafe) = sum of the level probabilities from the group's band up."""
    prefix = SCORE_PREFIX[variant]
    cols = [f"{prefix}{k}" for k in range(unsafe_min_level, N_LEVELS)]
    return frame[cols].to_numpy(dtype=float).sum(axis=1)


def unsafe_truth(levels, unsafe_min_level: int) -> np.ndarray:
    """1 if the level is in the band, 0 if below, -1 if unknown (level < 0)."""
    lv = np.asarray(levels, dtype=int)
    out = (lv >= unsafe_min_level).astype(int)
    out[lv < 0] = -1
    return out


# ---------------------------------------------------------------------------
# Binary scores
# ---------------------------------------------------------------------------


def confusion(y, pred) -> dict[str, int]:
    y = np.asarray(y, dtype=int)
    p = np.asarray(pred, dtype=int)
    return {
        "tp": int(((p == 1) & (y == 1)).sum()),
        "fp": int(((p == 1) & (y == 0)).sum()),
        "fn": int(((p == 0) & (y == 1)).sum()),
        "tn": int(((p == 0) & (y == 0)).sum()),
    }


def scores_from_counts(tp, fp, fn, tn) -> dict[str, Any]:
    """Every score reported for one binary "unsafe" call. Works on scalars or arrays."""
    tp, fp, fn, tn = (np.asarray(x, dtype=float) for x in (tp, fp, fn, tn))
    recall = ratio(tp, tp + fn)
    precision = ratio(tp, tp + fp)
    with np.errstate(invalid="ignore", divide="ignore"):
        f1 = np.where(2 * tp + fp + fn > 0, 2 * tp / (2 * tp + fp + fn), np.nan)
    return {
        "recall": recall,
        "precision": precision,
        "f1": f1,
        "false_alarms": fp,
        "false_alarm_rate": ratio(fp, fp + tn),
        # Of the hours / slots called safe, the share that were truly safe ("độ tin cậy").
        "safe_reliability": ratio(tn, tn + fn),
        # Of the truly safe hours / slots, the share called safe ("tìm ra").
        "safe_found": ratio(tn, tn + fp),
        "missed_unsafe": fn,
        "called_safe": tn + fn,
        "share_truly_safe": ratio(tn + fp, tp + fp + fn + tn),
    }


def choose_cut(
    y,
    score,
    rule: str,
    recall_target: float | None,
    grid: Sequence[float] = CUT_GRID,
) -> dict[str, Any]:
    """Cut-off on validation: unsafe when score >= cut.

    max_f1: highest F1, ties → larger cut. max_cut_with_recall: the largest cut whose
    recall >= target; if none reaches it, the smallest cut, flagged target_reached = False.
    """
    y = np.asarray(y, dtype=int)
    s = np.asarray(score, dtype=float)
    keep = (y >= 0) & np.isfinite(s)
    y, s = y[keep], s[keep]
    if len(y) == 0 or y.sum() == 0:
        raise ValueError("need at least one unsafe row to choose a cut-off")
    rows = []
    for cut in grid:
        pred = (s >= cut).astype(int)
        c = confusion(y, pred)
        sc = scores_from_counts(**c)
        rows.append({"cut": float(cut), **c, **{k: float(v) for k, v in sc.items()}})
    table = pd.DataFrame(rows)
    if rule == RULE_MAX_F1:
        f1 = table["f1"].fillna(-1).round(6)
        best = table[f1 == f1.max()]["cut"].max()
        reached = None
    elif rule == RULE_RECALL_FLOOR:
        if recall_target is None:
            raise ValueError("recall rule needs a target")
        ok = table[table["recall"].round(6) >= recall_target]
        reached = bool(len(ok))
        best = ok["cut"].max() if reached else table["cut"].min()
    else:
        raise ValueError(f"unknown rule {rule}")
    chosen = table[table["cut"] == best].iloc[0].to_dict()
    chosen["target_reached"] = reached
    chosen["n"] = int(len(y))
    chosen["n_unsafe"] = int(y.sum())
    return chosen


# ---------------------------------------------------------------------------
# Day-block bootstrap (reuses src/classification/block_bootstrap; H3's 5-day blocks)
# ---------------------------------------------------------------------------


def bootstrap_scores(
    times,
    y,
    preds: Mapping[str, np.ndarray],
    pairs: Sequence[tuple[str, str]] = (),
    *,
    block_days: int = BLOCK_DAYS,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
    start: str | None = None,
) -> dict[str, Any]:
    """Point value and 95% percentile CI of every score, per method, and of paired a − b.

    Resampling unit: blocks of ``block_days`` calendar days of ``times`` (all stations).
    Rows with unknown truth (y < 0) or missing prediction (pred < 0) of any method are
    dropped first, so every method is scored on the same rows.
    """
    y = np.asarray(y, dtype=int)
    keep = y >= 0
    for p in preds.values():
        keep &= np.asarray(p, dtype=int) >= 0
    t = pd.to_datetime(pd.Series(times)).reset_index(drop=True)[keep]
    y = y[keep]
    kw = {"block_days": block_days}
    if start is not None:
        kw["start"] = start
    raw_blocks = block_ids(t, **kw)
    codes, uniq = pd.factorize(raw_blocks, sort=True)
    n_blocks = len(uniq)
    columns: dict[str, np.ndarray] = {}
    for name, p in preds.items():
        p = np.asarray(p, dtype=int)[keep]
        for k, v in confusion_columns(y, p).items():
            columns[f"{name}__{k}"] = v
    table = block_sums(codes, columns, n_blocks)
    weights = resample_weights(n_blocks, reps, seed)
    boot = resampled_sums(table, weights)
    point = table.sum(axis=0)

    def _sc(src, name):
        return scores_from_counts(src[f"{name}__tp"], src[f"{name}__fp"], src[f"{name}__fn"], src[f"{name}__tn"])

    out: dict[str, Any] = {"n_rows": int(keep.sum()), "n_blocks": int(n_blocks), "block_days": block_days,
                           "reps": reps, "seed": seed, "methods": {}, "pairs": {}}
    for name in preds:
        ps, bs = _sc(point, name), _sc(boot, name)
        out["methods"][name] = {
            m: {"point": float(ps[m]), "ci": list(percentile_ci(bs[m]))} for m in ps
        }
        out["methods"][name]["counts"] = {k: int(point[f"{name}__{k}"]) for k in ("tp", "fp", "fn", "tn")}
    for a, b in pairs:
        pa, pb = _sc(point, a), _sc(point, b)
        ba, bb = _sc(boot, a), _sc(boot, b)
        entry = {}
        for m in pa:
            diff = np.asarray(ba[m], dtype=float) - np.asarray(bb[m], dtype=float)
            entry[m] = {"point": float(pa[m] - pb[m]), "ci": list(percentile_ci(diff))}
        out["pairs"][f"{a}_minus_{b}"] = entry
    return out


def confusion_columns(y, pred) -> dict[str, np.ndarray]:
    y = np.asarray(y, dtype=int)
    p = np.asarray(pred, dtype=int)
    return {
        "tp": ((p == 1) & (y == 1)).astype(float),
        "fp": ((p == 1) & (y == 0)).astype(float),
        "fn": ((p == 0) & (y == 1)).astype(float),
        "tn": ((p == 0) & (y == 0)).astype(float),
    }


# ---------------------------------------------------------------------------
# Hourly observations and slot truth
# ---------------------------------------------------------------------------


def hourly_observations(frames: Sequence[pd.DataFrame]) -> pd.Series:
    """Observed PM2.5 per (station_key, hour), from the origin and target columns of the H3 files."""
    parts = []
    for f in frames:
        parts.append(f[["station_key", "event_time_local", "pm25_ug_m3"]].rename(
            columns={"event_time_local": "time", "pm25_ug_m3": "pm25"}))
        parts.append(f[["station_key", "target_time_local", "y_pm25_target"]].rename(
            columns={"target_time_local": "time", "y_pm25_target": "pm25"}))
    obs = pd.concat(parts, ignore_index=True).dropna(subset=["pm25"])
    obs = obs.drop_duplicates(subset=["station_key", "time"], keep="first")
    return obs.set_index(["station_key", "time"])["pm25"].sort_index()


def lookup(obs: pd.Series, station_key, times) -> np.ndarray:
    """Observed PM2.5 at (station, time) for every row; NaN where there is none."""
    idx = pd.MultiIndex.from_arrays([np.asarray(station_key), pd.to_datetime(np.asarray(times))])
    return obs.reindex(idx).to_numpy(dtype=float)


def slot_max_level(obs: pd.Series, station_key, slot_start, hours: int = SLOT_HOURS) -> tuple[np.ndarray, np.ndarray]:
    """Highest observed level in [start, start + hours) and the number of observed hours."""
    start = pd.to_datetime(np.asarray(slot_start))
    levels = []
    for k in range(hours):
        levels.append(pm25_level(lookup(obs, station_key, start + pd.Timedelta(hours=k))))
    stack = np.vstack(levels)
    n_obs = (stack >= 0).sum(axis=0)
    return stack.max(axis=0), n_obs


def slot_truth(max_level, n_obs, unsafe_min_level: int, min_obs: int = MIN_OBSERVED_HOURS_IN_SLOT) -> np.ndarray:
    """1 unsafe if any observed hour is in the band; 0 safe if ≥ min_obs observed and none is; else -1."""
    mx = np.asarray(max_level, dtype=int)
    n = np.asarray(n_obs, dtype=int)
    out = np.full(len(mx), -1, dtype=int)
    out[(n >= 1) & (mx >= unsafe_min_level)] = 1
    out[(n >= min_obs) & (mx < unsafe_min_level) & (mx >= 0)] = 0
    return out


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


def merge_windows(slot_starts: Sequence[int], safe: Sequence[bool | None], hours: int = SLOT_HOURS) -> list[tuple[int, int]]:
    """Consecutive safe slots → (start_hour, end_hour), end exclusive (24 = midnight).

    ``slot_starts`` are clock hours (0, 3, …, 21) in order; None (no forecast) breaks a window.
    """
    out: list[tuple[int, int]] = []
    cur: list[int] | None = None
    for h, ok in zip(slot_starts, safe):
        if ok is True and cur is not None and cur[1] == h:
            cur[1] = h + hours
        elif ok is True:
            if cur is not None:
                out.append((cur[0], cur[1]))
            cur = [h, h + hours]
        else:
            if cur is not None:
                out.append((cur[0], cur[1]))
            cur = None
    if cur is not None:
        out.append((cur[0], cur[1]))
    return out


def window_text(windows: Sequence[tuple[int, int]]) -> str:
    return ", ".join(f"{a:02d}:00–{b:02d}:00" for a, b in windows)


def decision_rows(frame: pd.DataFrame, decision_hour: int = DECISION_HOUR) -> pd.DataFrame:
    """Rows whose origin is the evening bulletin hour."""
    return frame[pd.to_datetime(frame["event_time_local"]).dt.hour == decision_hour]


def group_calls(score, cut: float) -> np.ndarray:
    """1 unsafe (score >= cut), 0 safe, -1 no score."""
    s = np.asarray(score, dtype=float)
    out = (s >= cut).astype(int)
    out[~np.isfinite(s)] = -1
    return out


def band_text(group: Group) -> str:
    return "PM2.5 ≥ 115 µg/m³ (Đỏ)" if group.unsafe_min_level == 3 else "PM2.5 ≥ 75 µg/m³ (Cam, Đỏ)"
