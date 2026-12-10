"""Seeded fault injection into the test half-year (plan §3.4.1).

Five fault types, written before any detector was run on test:
  DROP   reading falls to 3 µg/m³ for 1-3 hours
  SPIKE  reading multiplied by U(3, 5) for 1-3 hours
  STUCK  reading frozen at its value at the first fault hour for 6-48 hours
  DRIFT  reading multiplied by 1 + d * (i+1)/n, d = ±U(0.2, 0.5), for 3-14 days
  NOISE  reading multiplied by exp(N(0, 3 s)), s = robust SD of the station's
         hour-to-hour log change on train, for 1-3 days. No detector was
         designed for this one ("unseen"); it is reported separately.
Only hours with an observed reading are changed; a missing hour stays missing.
Corrupted values are rounded to whole µg/m³ (the UCI resolution), floor 1.
Faults at the same station never overlap and are at least INJECT_BUFFER_HOURS
apart. Each replicate is ~1% of test station-hours and uses its own seed
``(INJECT_SEED, replicate)``, so a replicate is reproducible on its own.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quality import constants as C

PLACEMENT_ORDER = ("DRIFT", "NOISE", "STUCK", "SPIKE", "DROP")
MAX_TRIES = 5000


def noise_scale_by_station(pm: np.ndarray, train_rows: np.ndarray) -> np.ndarray:
    """1.4826 * MAD of hour-to-hour change in log1p PM2.5 on train, per station column."""
    lp = np.log1p(np.clip(pm, 0.0, None))
    d = np.vstack([np.full((1, pm.shape[1]), np.nan), np.diff(lp, axis=0)])
    out = np.zeros(pm.shape[1])
    for j in range(pm.shape[1]):
        v = d[train_rows, j]
        v = v[np.isfinite(v)]
        out[j] = C.MAD_TO_SD * float(np.median(np.abs(v - np.median(v))))
    return out


def plan_faults(
    times: pd.DatetimeIndex,
    station_keys: list[int],
    station_names: list[str],
    pm: np.ndarray,
    replicate: int,
    *,
    seed: int = C.INJECT_SEED,
    counts: dict[str, int] | None = None,
) -> pd.DataFrame:
    """Fault episodes for one replicate. Deterministic given (seed, replicate)."""
    counts = counts or C.INJECT_COUNTS
    rng = np.random.default_rng([seed, replicate])
    lo = times.get_loc(pd.Timestamp(C.INJECT_START))
    hi = times.get_loc(pd.Timestamp(C.INJECT_END))
    busy = np.zeros(pm.shape, dtype=bool)
    rows = []
    fid = 0
    for ftype in PLACEMENT_ORDER:
        for _ in range(counts.get(ftype, 0)):
            dmin, dmax = C.INJECT_HOURS[ftype]
            for _try in range(MAX_TRIES):
                j = int(rng.integers(0, pm.shape[1]))
                dur = int(rng.integers(dmin, dmax + 1))
                start = int(rng.integers(lo, hi - dur + 2))
                end = start + dur - 1
                b0, b1 = max(lo, start - C.INJECT_BUFFER_HOURS), min(hi, end + C.INJECT_BUFFER_HOURS)
                if busy[b0 : b1 + 1, j].any():
                    continue
                seg = pm[start : end + 1, j]
                if ftype in ("DROP", "SPIKE") and not np.isfinite(seg).all():
                    continue
                if ftype == "STUCK" and not np.isfinite(seg[0]):
                    continue
                if np.isfinite(seg).sum() < max(1, dur // 2):
                    continue
                break
            else:
                raise RuntimeError(f"could not place a {ftype} fault in replicate {replicate}")
            busy[start : end + 1, j] = True
            if ftype == "SPIKE":
                param = float(rng.uniform(*C.INJECT_SPIKE_FACTOR))
            elif ftype == "DRIFT":
                param = float(rng.choice([-1.0, 1.0]) * rng.uniform(*C.INJECT_DRIFT_FRACTION))
            elif ftype == "STUCK":
                param = float(pm[start, j])
            elif ftype == "DROP":
                param = C.INJECT_DROP_VALUE
            else:
                param = C.INJECT_NOISE_MULTIPLIER
            rows.append(
                {
                    "replicate": replicate,
                    "fault_id": f"r{replicate:02d}-f{fid:03d}",
                    "fault_type": ftype,
                    "station_key": int(station_keys[j]),
                    "station_name": station_names[j],
                    "col": j,
                    "start": times[start],
                    "end": times[end],
                    "start_idx": start,
                    "end_idx": end,
                    "n_hours": dur,
                    "param": param,
                    "noise_seed": int(rng.integers(0, 2**31 - 1)),
                }
            )
            fid += 1
    return pd.DataFrame(rows).sort_values(["start", "station_key"]).reset_index(drop=True)


def apply_faults(pm: np.ndarray, episodes: pd.DataFrame, noise_scale: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Corrupted copy of ``pm`` and the truth mask (fault hour with a reading).

    The input array is not modified.
    """
    out = pm.copy()
    truth = np.zeros(pm.shape, dtype=bool)
    for ep in episodes.itertuples(index=False):
        j, s, e = int(ep.col), int(ep.start_idx), int(ep.end_idx)
        seg = pm[s : e + 1, j].copy()
        ok = np.isfinite(seg)
        n = len(seg)
        if ep.fault_type == "DROP":
            new = np.full(n, C.INJECT_DROP_VALUE)
        elif ep.fault_type == "SPIKE":
            new = seg * ep.param
        elif ep.fault_type == "STUCK":
            new = np.full(n, ep.param)
        elif ep.fault_type == "DRIFT":
            new = seg * (1.0 + ep.param * (np.arange(1, n + 1) / n))
        elif ep.fault_type == "NOISE":
            eps = np.random.default_rng(int(ep.noise_seed)).normal(0.0, ep.param * noise_scale[j], size=n)
            new = seg * np.exp(eps)
        else:
            raise ValueError(ep.fault_type)
        if ep.fault_type != "DROP":
            new = np.maximum(np.round(new), 1.0)
        out[s : e + 1, j] = np.where(ok, new, seg)
        truth[s : e + 1, j] = ok
    return out, truth


def corrupted_panel(panel: pd.DataFrame, times: pd.DatetimeIndex, station_keys: list[int], pm_corrupt: np.ndarray) -> pd.DataFrame:
    """Long panel copy with ``pm25`` replaced by the corrupted grid; ``pm25_clean`` keeps the original."""
    out = panel.copy()
    out["pm25_clean"] = out["pm25"]
    t_idx = times.get_indexer(pd.to_datetime(out["event_time_local"]))
    s_pos = {k: j for j, k in enumerate(station_keys)}
    j_idx = out["station_key"].map(s_pos).to_numpy()
    out["pm25"] = pm_corrupt[t_idx, j_idx]
    return out
