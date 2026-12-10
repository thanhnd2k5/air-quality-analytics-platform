"""Day-block bootstrap for paired comparisons of alert classifiers.

Neighbouring hours at one station, and the twelve stations at one hour, are
not independent: a smog episode is one weather event seen many times. A test
that treats every station-hour as an independent trial (McNemar) therefore
reports p-values that are far too small. Here the resampling unit is a
calendar day of the origin hour, carrying all of its station-hours, so the
dependence inside a day stays inside the block.

Counts are summed per day once; a resample is a vector of day multiplicities,
so 1,000 resamples are a single matrix product.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

BOOTSTRAP_RESAMPLES = 1000
BOOTSTRAP_SEED = 42
CI_LEVEL = 0.95


def day_codes(times) -> tuple[np.ndarray, pd.Index]:
    """Integer day index for every row and the sorted list of days."""
    days = pd.to_datetime(pd.Series(times)).dt.normalize()
    codes, uniques = pd.factorize(days, sort=True)
    if (codes < 0).any():
        raise ValueError("every row needs a timestamp")
    return codes.astype(np.int64), pd.Index(uniques)


def resample_weights(n_blocks: int, n_resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> np.ndarray:
    """(n_resamples, n_blocks) multiplicities. Each row draws n_blocks days with replacement."""
    if n_blocks < 1:
        raise ValueError("need at least one block")
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, n_blocks, size=(n_resamples, n_blocks))
    weights = np.zeros((n_resamples, n_blocks), dtype=np.int64)
    rows = np.repeat(np.arange(n_resamples), n_blocks)
    np.add.at(weights, (rows, draws.ravel()), 1)
    return weights


def block_sums(codes: np.ndarray, columns: Mapping[str, np.ndarray], n_blocks: int) -> pd.DataFrame:
    """Sum each per-row count column inside each block."""
    out = {}
    for name, values in columns.items():
        arr = np.asarray(values, dtype=float)
        if len(arr) != len(codes):
            raise ValueError(f"{name}: length {len(arr)} != {len(codes)}")
        out[name] = np.bincount(codes, weights=arr, minlength=n_blocks)
    return pd.DataFrame(out)


def resampled_sums(table: pd.DataFrame, weights: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame(weights @ table.to_numpy(dtype=float), columns=table.columns)


def percentile_ci(samples, level: float = CI_LEVEL) -> tuple[float, float]:
    values = np.asarray(samples, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return (float("nan"), float("nan"))
    alpha = (1.0 - level) / 2.0
    lo, hi = np.quantile(values, [alpha, 1.0 - alpha])
    return (float(lo), float(hi))


def f1_from_counts(tp, fp, fn):
    tp = np.asarray(tp, dtype=float)
    denom = 2 * tp + np.asarray(fp, dtype=float) + np.asarray(fn, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(denom > 0, 2 * tp / denom, np.nan)


def ratio(num, den):
    num = np.asarray(num, dtype=float)
    den = np.asarray(den, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / den, np.nan)


def model_count_columns(state, y_alert, pred, prefix: str) -> dict[str, np.ndarray]:
    """Per-row indicators that every reported score is built from."""
    s = np.asarray(state, dtype=int)
    y = np.asarray(y_alert, dtype=int)
    p = np.asarray(pred, dtype=int)
    switch = y != s
    ok = p == y
    return {
        f"{prefix}tp": ((p == 1) & (y == 1)).astype(float),
        f"{prefix}fp": ((p == 1) & (y == 0)).astype(float),
        f"{prefix}fn": ((p == 0) & (y == 1)).astype(float),
        f"{prefix}sw_ok": (switch & ok).astype(float),
        f"{prefix}up_ok": (switch & (s == 0) & ok).astype(float),
        f"{prefix}down_ok": (switch & (s == 1) & ok).astype(float),
    }


def scores_from_sums(sums: pd.DataFrame, prefix: str) -> dict[str, np.ndarray]:
    return {
        "f1": f1_from_counts(sums[f"{prefix}tp"], sums[f"{prefix}fp"], sums[f"{prefix}fn"]),
        "switch_accuracy": ratio(sums[f"{prefix}sw_ok"], sums["n_switch"]),
        "switch_up_accuracy": ratio(sums[f"{prefix}up_ok"], sums["n_up"]),
        "switch_down_accuracy": ratio(sums[f"{prefix}down_ok"], sums["n_down"]),
        "false_alarms": np.asarray(sums[f"{prefix}fp"], dtype=float),
        "onsets_detected": np.asarray(sums[f"{prefix}up_ok"], dtype=float),
    }


def paired_day_bootstrap(
    times,
    state,
    y_alert,
    preds: Mapping[str, np.ndarray],
    pairs: Sequence[tuple[str, str]],
    *,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> dict[str, Any]:
    """Point value and percentile CI of (a − b) for every pair, resampling days.

    Every model is scored on the same resampled days, so the differences are paired.
    """
    codes, days = day_codes(times)
    s = np.asarray(state, dtype=int)
    y = np.asarray(y_alert, dtype=int)
    switch = y != s
    columns: dict[str, np.ndarray] = {
        "n": np.ones(len(y)),
        "n_switch": switch.astype(float),
        "n_up": (switch & (s == 0)).astype(float),
        "n_down": (switch & (s == 1)).astype(float),
    }
    for name, pred in preds.items():
        columns.update(model_count_columns(s, y, pred, f"{name}__"))
    table = block_sums(codes, columns, len(days))
    weights = resample_weights(len(days), n_resamples, seed)
    boot = resampled_sums(table, weights)
    point = table.sum(axis=0).to_frame().T

    per_model = {}
    for name in preds:
        point_scores = {k: float(v[0]) for k, v in scores_from_sums(point, f"{name}__").items()}
        boot_scores = scores_from_sums(boot, f"{name}__")
        per_model[name] = {
            metric: {
                "point": point_scores[metric],
                "ci": list(percentile_ci(boot_scores[metric], level)),
            }
            for metric in point_scores
        }

    comparisons = {}
    for a, b in pairs:
        pa = scores_from_sums(point, f"{a}__")
        pb = scores_from_sums(point, f"{b}__")
        ba = scores_from_sums(boot, f"{a}__")
        bb = scores_from_sums(boot, f"{b}__")
        entry = {}
        for metric in pa:
            diff = ba[metric] - bb[metric]
            finite = diff[np.isfinite(diff)]
            entry[metric] = {
                "point": float(pa[metric][0] - pb[metric][0]),
                "ci": list(percentile_ci(diff, level)),
                "share_resamples_above_0": float(np.mean(finite > 0)) if len(finite) else float("nan"),
                "share_resamples_below_0": float(np.mean(finite < 0)) if len(finite) else float("nan"),
            }
        comparisons[f"{a}_minus_{b}"] = entry
    return {
        "block": "calendar day of event_time_local, all stations and hours of that day",
        "n_blocks": int(len(days)),
        "first_day": str(days.min().date()),
        "last_day": str(days.max().date()),
        "n_rows": int(len(y)),
        "n_resamples": int(n_resamples),
        "seed": int(seed),
        "ci_level": float(level),
        "ci_method": "percentile",
        "models": per_model,
        "comparisons": comparisons,
    }
