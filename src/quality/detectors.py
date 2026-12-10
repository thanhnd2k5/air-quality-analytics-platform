"""Detectors for broken station readings (plan §3.2).

All arrays are (T, S): a complete hourly grid of T hours by S stations.

Causal mode reads hours <= t only:
- SPIKE_DROP / SPIKE_UP: z <= -k_drop or z >= k_up, and |obs - virtual| >= gap.
  Optionally OR-ed with the frozen ``suspect_spatiotemporal_causal`` flag.
- STUCK: the run ending at t has every reading inside a 1 µg/m³ band for >= L
  hours, while the median of the other stations moved >= X µg/m³ over it.
- DRIFT: two-sided CUSUM on clipped z, alarm while S+ or S- > h_c.
Offline mode may read t+1 and later (review and label cleaning only):
- SPIKE_DROP also OR-ed with the frozen offline ``suspect_spatiotemporal``.
- STUCK flags the whole run once it qualifies.
- DRIFT is back-filled to the last hour the CUSUM was at 0 before the alarm.
PM25_GT_PM10 is a soft display flag in both modes, never an alarm.
"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from src.quality.constants import (
    ALARM_CODES,
    CUSUM_CAP_FACTOR,
    CUSUM_CLIP,
    CUSUM_K,
    PM25_GT_PM10_MARGIN_UG,
    SPIKE_MIN_GAP_UG,
    STUCK_OTHERS_RANGE_UG,
    STUCK_TOL_UG,
)

MODES = ("causal", "offline")


@dataclass(frozen=True)
class Thresholds:
    k_drop: float
    k_up: float
    stuck_hours: int
    cusum_h: float
    or_frozen_causal: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------


def spike_masks(z: np.ndarray, obs: np.ndarray, virtual: np.ndarray, k_drop: float, k_up: float,
                min_gap: float = SPIKE_MIN_GAP_UG) -> tuple[np.ndarray, np.ndarray]:
    gap = np.abs(obs - virtual)
    big = np.isfinite(gap) & (gap >= min_gap) & np.isfinite(z)
    with np.errstate(invalid="ignore"):
        drop = big & (z <= -k_drop)
        up = big & (z >= k_up)
    return drop, up


def others_median(pm: np.ndarray) -> np.ndarray:
    """Median of the OTHER stations at each hour, per station column."""
    out = np.full(pm.shape, np.nan)
    for j in range(pm.shape[1]):
        block = np.delete(pm, j, axis=1)
        finite = np.isfinite(block)
        cnt = finite.sum(axis=1)
        with np.errstate(all="ignore"):
            med = np.nanmedian(np.where(finite, block, np.nan), axis=1) if block.size else np.nan
        out[:, j] = np.where(cnt > 0, med, np.nan)
    return out


def flat_run_start(x: np.ndarray, tol: float = STUCK_TOL_UG) -> np.ndarray:
    """For each t, the first index of the longest run ending at t whose values
    stay within a band of width ``tol``. -1 where x[t] is missing. Causal."""
    n = len(x)
    start = np.full(n, -1, dtype=np.int64)
    maxq: deque[int] = deque()
    minq: deque[int] = deque()
    left = 0
    for t in range(n):
        v = x[t]
        if not np.isfinite(v):
            maxq.clear()
            minq.clear()
            left = t + 1
            continue
        while maxq and x[maxq[-1]] <= v:
            maxq.pop()
        maxq.append(t)
        while minq and x[minq[-1]] >= v:
            minq.pop()
        minq.append(t)
        while x[maxq[0]] - x[minq[0]] > tol + 1e-9:
            left += 1
            while maxq and maxq[0] < left:
                maxq.popleft()
            while minq and minq[0] < left:
                minq.popleft()
        start[t] = left
    return start


def window_range(y: np.ndarray, start: np.ndarray) -> np.ndarray:
    """max - min of finite y over [start[t], t]; start must be non-decreasing
    where >= 0. NaN where the window has no finite value or start < 0."""
    n = len(y)
    out = np.full(n, np.nan)
    maxq: deque[int] = deque()
    minq: deque[int] = deque()
    for t in range(n):
        s = start[t]
        if s < 0:
            maxq.clear()
            minq.clear()
            continue
        v = y[t]
        if np.isfinite(v):
            while maxq and y[maxq[-1]] <= v:
                maxq.pop()
            maxq.append(t)
            while minq and y[minq[-1]] >= v:
                minq.pop()
            minq.append(t)
        while maxq and maxq[0] < s:
            maxq.popleft()
        while minq and minq[0] < s:
            minq.popleft()
        if maxq and minq:
            out[t] = y[maxq[0]] - y[minq[0]]
    return out


def stuck_components(pm: np.ndarray, oth_med: np.ndarray, tol: float = STUCK_TOL_UG) -> dict[str, np.ndarray]:
    """Run start, run length and the others' median range over the run, per hour. Causal."""
    start = np.full(pm.shape, -1, dtype=np.int64)
    rng = np.full(pm.shape, np.nan)
    for j in range(pm.shape[1]):
        start[:, j] = flat_run_start(pm[:, j], tol)
        rng[:, j] = window_range(oth_med[:, j], start[:, j])
    idx = np.arange(pm.shape[0])[:, None]
    length = np.where(start >= 0, idx - start + 1, 0)
    return {"start": start, "length": length, "others_range": rng}


def stuck_from_components(comp: dict[str, np.ndarray], hours: int,
                          others_range: float = STUCK_OTHERS_RANGE_UG) -> tuple[np.ndarray, np.ndarray]:
    """(causal, offline) STUCK masks for run length >= ``hours``."""
    rng = comp["others_range"]
    causal = (comp["length"] >= hours) & np.isfinite(rng) & (rng >= others_range)
    offline = causal.copy()
    for t, j in zip(*np.nonzero(causal)):
        offline[comp["start"][t, j] : t + 1, j] = True
    return causal, offline


def stuck_masks(pm: np.ndarray, oth_med: np.ndarray, hours: int,
                tol: float = STUCK_TOL_UG, others_range: float = STUCK_OTHERS_RANGE_UG) -> tuple[np.ndarray, np.ndarray]:
    """(causal, offline) STUCK masks."""
    return stuck_from_components(stuck_components(pm, oth_med, tol), hours, others_range)


def cusum_stats(z: np.ndarray, h: float, k: float = CUSUM_K, clip: float = CUSUM_CLIP,
                cap_factor: float = CUSUM_CAP_FACTOR) -> tuple[np.ndarray, np.ndarray]:
    """Two-sided CUSUM on clipped z. A missing z holds the statistic. Causal."""
    zc = np.clip(z, -clip, clip)
    cap = cap_factor * h
    pos = np.zeros(z.shape)
    neg = np.zeros(z.shape)
    sp = np.zeros(z.shape[1])
    sn = np.zeros(z.shape[1])
    for t in range(z.shape[0]):
        row = zc[t]
        ok = np.isfinite(row)
        r = np.where(ok, row, 0.0)
        sp = np.where(ok, np.minimum(np.maximum(0.0, sp + r - k), cap), sp)
        sn = np.where(ok, np.minimum(np.maximum(0.0, sn - r - k), cap), sn)
        pos[t] = sp
        neg[t] = sn
    return pos, neg


def drift_masks(z: np.ndarray, h: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(causal, offline, S+, S-)."""
    pos, neg = cusum_stats(z, h)
    causal = (pos > h) | (neg > h)
    offline = causal.copy()
    for stat in (pos, neg):
        alarm = stat > h
        for j in range(z.shape[1]):
            a = alarm[:, j]
            starts = np.flatnonzero(a & ~np.concatenate([[False], a[:-1]]))
            if len(starts) == 0:
                continue
            zero = np.flatnonzero(stat[:, j] <= 0.0)
            for s in starts:
                k = np.searchsorted(zero, s) - 1
                begin = zero[k] + 1 if k >= 0 else 0
                offline[begin:s, j] = True
    return causal, offline, pos, neg


def pm25_gt_pm10_mask(pm25: np.ndarray, pm10: np.ndarray, margin: float = PM25_GT_PM10_MARGIN_UG) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.isfinite(pm25) & np.isfinite(pm10) & (pm25 - pm10 >= margin)


# ---------------------------------------------------------------------------
# Full detector run
# ---------------------------------------------------------------------------


def run_detectors(
    pm: np.ndarray,
    virtual: np.ndarray,
    z: np.ndarray,
    th: Thresholds,
    *,
    st_causal: np.ndarray | None = None,
    st_offline: np.ndarray | None = None,
    pm10: np.ndarray | None = None,
    oth_med: np.ndarray | None = None,
) -> dict[str, dict[str, np.ndarray]]:
    """Masks per mode and reason code. Hours with no observed PM2.5 are never flagged."""
    observed = np.isfinite(pm)
    drop, up = spike_masks(z, pm, virtual, th.k_drop, th.k_up)
    if oth_med is None:
        oth_med = others_median(pm)
    stuck_c, stuck_o = stuck_masks(pm, oth_med, th.stuck_hours)
    drift_c, drift_o, _, _ = drift_masks(z, th.cusum_h)
    soft = pm25_gt_pm10_mask(pm, pm10) if pm10 is not None else np.zeros(pm.shape, dtype=bool)

    drop_c = drop.copy()
    if th.or_frozen_causal and st_causal is not None:
        drop_c |= st_causal
    drop_o = drop.copy()
    if st_offline is not None:
        drop_o |= st_offline
    out = {
        "causal": {"SPIKE_DROP": drop_c, "SPIKE_UP": up, "STUCK": stuck_c, "DRIFT": drift_c, "PM25_GT_PM10": soft},
        "offline": {"SPIKE_DROP": drop_o, "SPIKE_UP": up, "STUCK": stuck_o, "DRIFT": drift_o, "PM25_GT_PM10": soft},
    }
    for mode in out:
        for code in out[mode]:
            out[mode][code] = out[mode][code] & observed
    return out


def alarm_union(masks: dict[str, np.ndarray]) -> np.ndarray:
    u = np.zeros_like(next(iter(masks.values())), dtype=bool)
    for code in ALARM_CODES:
        u |= masks[code]
    return u


def episode_ids(mask: np.ndarray) -> np.ndarray:
    """Per column, consecutive True hours share an id (1, 2, ...); 0 elsewhere."""
    out = np.zeros(mask.shape, dtype=np.int64)
    for j in range(mask.shape[1]):
        m = mask[:, j]
        start = m & ~np.concatenate([[False], m[:-1]])
        out[:, j] = np.where(m, np.cumsum(start), 0)
    return out


def count_episodes(mask: np.ndarray, rows: np.ndarray) -> int:
    """Runs of consecutive True hours that intersect ``rows`` (boolean over T)."""
    sub = mask[rows]
    if sub.size == 0:
        return 0
    start = sub & ~np.vstack([np.zeros((1, sub.shape[1]), dtype=bool), sub[:-1]])
    return int(start.sum())


def flags_long(
    masks_by_mode: dict[str, dict[str, np.ndarray]],
    times: pd.DatetimeIndex,
    station_keys: list[int],
    station_names: list[str],
    pm: np.ndarray,
    virtual: np.ndarray,
    z: np.ndarray,
    *,
    rows: np.ndarray | None = None,
) -> pd.DataFrame:
    """One row per (station, hour, mode, reason). ``alarm_episode_id`` numbers the
    runs of the alarm union per station and mode ("<key>-<mode>-<n>"); soft-only
    hours get an empty id."""
    pieces = []
    keys = np.asarray(station_keys)
    names = np.asarray(station_names, dtype=object)
    for mode, masks in masks_by_mode.items():
        union = alarm_union(masks)
        eid = episode_ids(union)
        for code, mask in masks.items():
            m = mask if rows is None else (mask & rows[:, None])
            ti, sj = np.nonzero(m)
            if len(ti) == 0:
                continue
            ep = eid[ti, sj]
            ep_str = np.where(
                ep > 0,
                pd.Series(keys[sj]).astype(str).to_numpy() + f"-{mode}-" + pd.Series(ep).astype(str).to_numpy(),
                "",
            )
            pieces.append(
                pd.DataFrame(
                    {
                        "station_key": keys[sj].astype(np.int16),
                        "station_name": names[sj],
                        "event_time_local": times[ti],
                        "mode": mode,
                        "detector": code,
                        "is_alarm": code in ALARM_CODES,
                        "observed_pm25": pm[ti, sj].astype(np.float32),
                        "virtual_pm25": virtual[ti, sj].astype(np.float32),
                        "z": z[ti, sj].astype(np.float32),
                        "alarm_episode_id": ep_str,
                    }
                )
            )
    if not pieces:
        return pd.DataFrame(
            columns=["station_key", "station_name", "event_time_local", "mode", "detector", "is_alarm",
                     "observed_pm25", "virtual_pm25", "z", "alarm_episode_id"]
        )
    out = pd.concat(pieces, ignore_index=True)
    return out.sort_values(["mode", "station_key", "event_time_local", "detector"]).reset_index(drop=True)
