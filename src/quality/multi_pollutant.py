"""MULTI_POLLUTANT: an Isolation Forest next to the frozen H1 detectors (Data Guardian, step A).

Rule (written before any number on validation or test was computed):

* One pooled ``sklearn.ensemble.IsolationForest`` scores every station-hour
  with a PM2.5 reading. Features at station s, hour t (FEATURE_NAMES), all from
  hours <= t:
    - log1p of PM2.5, PM10, CO, NO2, SO2, O3 at t;
    - z of PM2.5 against the H1 virtual station at t (the virtual station reads
      only the other stations at t and t-1 and the weather at t). Train rows use
      the leave-one-train-year-out virtual values, so train z is not shrunk;
    - log ratios PM2.5/PM10 and PM2.5/CO at t, i.e. log1p(a) - log1p(b);
    - the 1-hour change of each pollutant, log1p(x_t) - log1p(x_{t-1}).
* Missing values, handled explicitly (no NaN reaches the forest):
    - PM2.5 missing at t: the hour is not scored and can never alarm (as in H1,
      a missing reading is not a broken reading);
    - another pollutant missing at t: last observed value at that station within
      the previous LOCF_HOURS hours; if none, that station's train median of
      log1p (both causal: nothing after t is read);
    - 1-hour change: 0 unless the pollutant is observed at both t and t-1
      (imputed values never create a change);
    - z missing (no virtual value): 0 in the features; the gate below then fails,
      so the hour cannot alarm in the gated detector.
* Fit on train only (2013-03 .. 2015-12, rows with a PM2.5 reading),
  hyper-parameters IF_PARAMS fixed a priori, not searched.
* Anomaly score = -score_samples (higher = stranger).
* Gate (primary detector), fixed a priori: an alarm also needs |z| >= Z_GATE.
  A sensor fault is local by definition; a reading that agrees with the station
  built from its neighbours is not a broken sensor. This is what keeps a
  city-wide event (all 12 stations x3) from being flagged. Z_GATE = 3: the
  smallest designed jump (x3) at the widest station-season scale of the H1
  virtual station (0.318 log units) gives z = log(3) / 0.318 = 3.45, so the gate
  does not block a designed jump at its first hour.
  The ungated forest is kept as a sensitivity row, with its own threshold.
* Threshold (THRESHOLD_RULE): on CLEAN validation (2016-01..06, 72
  station-months), scan scores from the strangest down; stop before the first
  score that would push the alarm episodes above BUDGET_EPISODES (0.25 per
  station-month = 18). The threshold is the midpoint between the last score
  kept and the first score refused, rounded to 6 decimals. An episode is a run
  of consecutive alarm hours at one station (``detectors.count_episodes``, the
  H1 definition). Real faults in validation count against the budget.
* IF_FROZEN_THRESHOLDS below is copied from threshold_val.json after
  ``--stage fit`` and before any test number. ``--stage test`` refuses to run
  when it is None, differs from threshold_val.json, or differs from a
  recomputation of the validation selection with the saved forest.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.quality import constants as C
from src.quality.detectors import count_episodes

# ---------------------------------------------------------------------------
# Constants (step A). Everything above IF_FROZEN_THRESHOLDS was fixed before
# any validation or test number.
# ---------------------------------------------------------------------------
POLLUTANTS = ("pm25", "pm10", "co", "no2", "so2", "o3")
FEATURE_NAMES = (
    *(f"log_{p}" for p in POLLUTANTS),
    "z_virtual",
    "log_ratio_pm25_pm10",
    "log_ratio_pm25_co",
    *(f"d1_log_{p}" for p in POLLUTANTS),
)
LOCF_HOURS = 3
IF_PARAMS = {
    "n_estimators": 300,
    "max_samples": 256,
    "max_features": 1.0,
    "bootstrap": False,
    "contamination": "auto",  # unused: the threshold is chosen on validation
    "random_state": C.RANDOM_STATE,
    "n_jobs": 1,
}
Z_GATE = 3.0
BUDGET_EPISODES_PER_STATION_MONTH = 0.25
VAL_STATION_MONTHS = C.N_STATIONS * C.EVAL_SPLIT_MONTHS  # 72
BUDGET_EPISODES = BUDGET_EPISODES_PER_STATION_MONTH * VAL_STATION_MONTHS  # 18
THRESHOLD_DECIMALS = 6
VARIANTS = ("gated", "ungated")
PRIMARY_VARIANT = "gated"

THRESHOLD_RULE = (
    "Clean validation 2016-01..06, causal. Scan the anomaly score (-score_samples) "
    "from the strangest hour down, adding tied scores together; stop before the "
    "first score whose hours push the alarm episodes (runs of consecutive alarm "
    "hours per station, H1 count_episodes) above 0.25 per station-month x 72 = 18. "
    "Threshold = midpoint of the last kept and first refused score, rounded to 6 "
    "decimals. Gated variant: only hours with |z| >= 3 are candidates."
)

OUT_DIR = C.OUT / "guardian" / "isolation"
FIG_DIR = C.OUT / "guardian" / "figures"
MODEL_PATH = OUT_DIR / "iforest.joblib"
THRESHOLD_JSON = OUT_DIR / "threshold_val.json"

# ---------------------------------------------------------------------------
# FROZEN thresholds: copied from threshold_val.json after `--stage fit` and
# before any test-period number. None means: not frozen yet.
# ---------------------------------------------------------------------------
# Frozen 2026-12-11 from threshold_val.json (clean validation, 72 station-months):
# gated 0.614452 -> 18 episodes, 18 hours (3,555 candidate hours with |z| >= 3);
# ungated 0.629047 -> 18 episodes, 18 hours. No test-period hour had been scored.
IF_FROZEN_THRESHOLDS: dict[str, float] | None = {
    "gated": 0.614452,
    "ungated": 0.629047,
}


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------


def _log1p(x: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.log1p(np.clip(x, 0.0, None))


def locf(x: np.ndarray, limit: int) -> np.ndarray:
    """Causal forward fill along axis 0, at most ``limit`` hours past the last reading."""
    return pd.DataFrame(x).ffill(limit=limit).to_numpy(dtype=float)


def train_fill_values(pol: dict[str, np.ndarray], train_rows: np.ndarray) -> np.ndarray:
    """(P, S) train median of log1p per pollutant and station (the last-resort fill)."""
    out = np.zeros((len(POLLUTANTS), next(iter(pol.values())).shape[1]))
    for i, p in enumerate(POLLUTANTS):
        lp = _log1p(pol[p][train_rows])
        with np.errstate(all="ignore"):
            med = np.nanmedian(lp, axis=0)
        out[i] = np.where(np.isfinite(med), med, 0.0)
    return out


def build_features(pol: dict[str, np.ndarray], z: np.ndarray, fill: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Feature cube (T, S, F) float32 and the mask of scorable hours (PM2.5 observed).

    Row t reads only rows <= t of every input (``pol`` arrays and ``z``).
    """
    T, S = z.shape
    X = np.zeros((T, S, len(FEATURE_NAMES)), dtype=np.float32)
    filled = {}
    for i, p in enumerate(POLLUTANTS):
        lp = _log1p(pol[p])
        obs = np.isfinite(lp)
        f = locf(lp, LOCF_HOURS)
        f = np.where(np.isfinite(f), f, fill[i][None, :])
        filled[p] = f
        X[:, :, i] = f
        prev_obs = np.vstack([np.zeros((1, S), dtype=bool), obs[:-1]])
        prev = np.vstack([np.full((1, S), np.nan), lp[:-1]])
        with np.errstate(invalid="ignore"):
            d1 = np.where(obs & prev_obs, lp - prev, 0.0)
        X[:, :, FEATURE_NAMES.index(f"d1_log_{p}")] = d1
    X[:, :, FEATURE_NAMES.index("z_virtual")] = np.where(np.isfinite(z), z, 0.0)
    X[:, :, FEATURE_NAMES.index("log_ratio_pm25_pm10")] = filled["pm25"] - filled["pm10"]
    X[:, :, FEATURE_NAMES.index("log_ratio_pm25_co")] = filled["pm25"] - filled["co"]
    scorable = np.isfinite(pol["pm25"])
    return X, scorable


# ---------------------------------------------------------------------------
# Fit and score
# ---------------------------------------------------------------------------


def fit_forest(X: np.ndarray, scorable: np.ndarray, train_rows: np.ndarray):
    from sklearn.ensemble import IsolationForest

    sel = scorable & train_rows[:, None]
    model = IsolationForest(**IF_PARAMS)
    model.fit(X[sel])
    return model


def anomaly_score(model, X: np.ndarray, scorable: np.ndarray, rows: np.ndarray | None = None,
                  chunk: int = 50_000) -> np.ndarray:
    """(T, S) float32 anomaly score (-score_samples); NaN where not scored or outside ``rows``."""
    sel = scorable if rows is None else scorable & rows[:, None]
    out = np.full(sel.shape, np.nan, dtype=np.float32)
    idx = np.flatnonzero(sel.ravel())
    flat = X.reshape(-1, X.shape[-1])
    vals = np.empty(len(idx), dtype=np.float32)
    for a in range(0, len(idx), chunk):
        b = idx[a : a + chunk]
        vals[a : a + len(b)] = -model.score_samples(flat[b])
    out.ravel()[idx] = vals
    return out


def gate_mask(z: np.ndarray, variant: str) -> np.ndarray:
    if variant == "ungated":
        return np.ones(z.shape, dtype=bool)
    if variant == "gated":
        with np.errstate(invalid="ignore"):
            return np.isfinite(z) & (np.abs(z) >= Z_GATE)
    raise ValueError(variant)


def alarms(score: np.ndarray, z: np.ndarray, threshold: float, variant: str) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.isfinite(score) & (score >= threshold) & gate_mask(z, variant)


# ---------------------------------------------------------------------------
# Threshold on clean validation
# ---------------------------------------------------------------------------


def select_threshold(score: np.ndarray, z: np.ndarray, rows: np.ndarray, variant: str,
                     budget: float = BUDGET_EPISODES) -> dict[str, Any]:
    """Apply THRESHOLD_RULE. ``rows`` is a boolean over T (validation hours)."""
    T, S = score.shape
    cand = np.isfinite(score) & rows[:, None] & gate_mask(z, variant)
    ti, sj = np.nonzero(cand)
    s = score[ti, sj].astype(float)
    order = np.argsort(-s, kind="stable")
    ti, sj, s = ti[order], sj[order], s[order]
    flagged = np.zeros((T, S), dtype=bool)
    episodes = 0
    kept = 0
    last_kept = None
    first_refused = None
    n = len(s)
    i = 0
    while i < n:
        k = i
        while k + 1 < n and s[k + 1] == s[i]:
            k += 1
        trial = episodes
        added = []
        for m in range(i, k + 1):
            t, j = ti[m], sj[m]
            up = t > 0 and rows[t - 1] and flagged[t - 1, j]
            dn = t + 1 < T and rows[t + 1] and flagged[t + 1, j]
            trial += 1 - int(up) - int(dn)
            flagged[t, j] = True
            added.append((t, j))
        if trial > budget:
            for t, j in added:
                flagged[t, j] = False
            first_refused = float(s[i])
            break
        episodes = trial
        kept = k + 1
        last_kept = float(s[i])
        i = k + 1
    if last_kept is None:
        raise RuntimeError("budget too small: even the strangest hour exceeds it")
    if first_refused is None:
        thr = last_kept
    else:
        thr = 0.5 * (last_kept + first_refused)
    thr = round(thr, THRESHOLD_DECIMALS)
    final = alarms(score, z, thr, variant) & rows[:, None]
    n_ep = count_episodes(final, rows)
    if n_ep > budget:  # rounding moved a tied hour in: step to the kept score itself
        thr = round(last_kept, THRESHOLD_DECIMALS)
        final = alarms(score, z, thr, variant) & rows[:, None]
        n_ep = count_episodes(final, rows)
    return {
        "variant": variant,
        "threshold": thr,
        "val_alarm_episodes": int(n_ep),
        "val_alarm_episodes_per_station_month": n_ep / VAL_STATION_MONTHS,
        "val_alarm_hours": int(final.sum()),
        "val_candidate_hours": int(cand.sum()),
        "val_scored_hours": int((np.isfinite(score) & rows[:, None]).sum()),
        "last_kept_score": last_kept,
        "first_refused_score": first_refused,
        "hours_kept_in_scan": int(kept),
        "budget_episodes": budget,
    }


def frozen_thresholds(*, check_json: bool = True, path: Path | None = None) -> dict[str, float]:
    """IF_FROZEN_THRESHOLDS, refusing to run before it is frozen or when it disagrees with the val file."""
    if IF_FROZEN_THRESHOLDS is None:
        raise RuntimeError(
            "IF_FROZEN_THRESHOLDS is None. Run scripts/run_multi_pollutant.py --stage fit, copy the "
            "thresholds from artifacts/quality/guardian/isolation/threshold_val.json into "
            "src/quality/multi_pollutant.py, then rerun."
        )
    frozen = {k: float(v) for k, v in IF_FROZEN_THRESHOLDS.items()}
    if set(frozen) != set(VARIANTS):
        raise RuntimeError(f"IF_FROZEN_THRESHOLDS needs keys {VARIANTS}, has {sorted(frozen)}")
    path = path or THRESHOLD_JSON
    if check_json:
        if not path.is_file():
            raise RuntimeError(f"{path} missing: run --stage fit first")
        picked = json.loads(path.read_text(encoding="utf-8"))
        check_against(frozen, {v: picked["selection"][v]["threshold"] for v in VARIANTS}, "threshold_val.json")
    return frozen


def check_against(frozen: dict[str, float], recomputed: dict[str, float], source: str) -> None:
    for v in VARIANTS:
        if v not in recomputed or abs(float(recomputed[v]) - float(frozen[v])) > 10 ** -THRESHOLD_DECIMALS / 2:
            raise RuntimeError(
                f"IF_FROZEN_THRESHOLDS[{v!r}] = {frozen.get(v)} differs from {source} ({recomputed.get(v)}); "
                "refusing to score test"
            )


# ---------------------------------------------------------------------------
# Episode helpers (same definitions as src/quality/evaluate.py)
# ---------------------------------------------------------------------------


def window_hits(mask: np.ndarray, episodes: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Per fault: detected (any alarm hour inside the window) and delay of the first one (NaN if none)."""
    det = np.zeros(len(episodes), dtype=bool)
    delay = np.full(len(episodes), np.nan)
    for i, ep in enumerate(episodes.itertuples(index=False)):
        hit = np.flatnonzero(mask[int(ep.start_idx) : int(ep.end_idx) + 1, int(ep.col)])
        if len(hit):
            det[i] = True
            delay[i] = float(hit[0])
    return det, delay
