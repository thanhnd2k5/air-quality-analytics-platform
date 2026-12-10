"""Glue: fit the virtual station, score a panel, choose and load thresholds."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import joblib
import numpy as np
import pandas as pd

from src.forecasting.spatial_quality import score_spatial_quality
from src.forecasting.split import assign_split
from src.quality import constants as C
from src.quality.detectors import (
    Thresholds,
    count_episodes,
    drift_masks,
    others_median,
    run_detectors,
    spike_masks,
    stuck_components,
    stuck_from_components,
)
from src.quality.virtual_station import (
    PanelArrays,
    VirtualStation,
    compare_methods,
    mad_scale,
    neighbor_index,
    oof_virtual,
    panel_arrays,
    pick_method,
    predict_method,
    residual_log,
    z_scores,
)


def split_of(times: pd.DatetimeIndex) -> np.ndarray:
    return assign_split(pd.Series(times)).fillna("none").to_numpy()


def stations_frame() -> pd.DataFrame:
    return pd.read_csv(C.STATIONS_CSV)


# ---------------------------------------------------------------------------
# Virtual station
# ---------------------------------------------------------------------------


def fit_virtual_station(panel: pd.DataFrame) -> tuple[VirtualStation, pd.DataFrame, np.ndarray]:
    """Compare candidates on val, keep the winner, compute the train MAD scale.

    Returns the virtual station, the comparison table and the train virtual
    used for the scale (out-of-fold for learned methods; NaN outside train).
    """
    arrays = panel_arrays(panel)
    neighbors = neighbor_index(arrays, stations_frame())
    split = split_of(arrays.times)
    train, val = split == "train", split == "val"
    table, fitted, preds = compare_methods(arrays, neighbors, train, val)
    method = pick_method(table)
    if method in ("histgb", "mlp"):
        train_virtual = oof_virtual(method, arrays, train)
        scale_source = "out-of-fold (leave one train year out)"
    else:
        train_virtual = preds[method]
        scale_source = "direct (no fitted parameters)"
    resid = residual_log(arrays.pm, train_virtual)
    scale = mad_scale(resid, arrays.times, train)
    vs = VirtualStation(
        method=method,
        station_keys=list(arrays.station_keys),
        station_names=list(arrays.station_names),
        neighbors=neighbors,
        models=fitted[method],
        scale=scale,
        meta={"pick_rule": C.VIRTUAL_PICK_RULE, "scale_source": scale_source},
    )
    train_virtual = np.where(train[:, None], train_virtual, np.nan)
    return vs, table, train_virtual


def save_virtual_station(vs: VirtualStation) -> None:
    C.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(vs, C.VIRTUAL_MODEL, compress=3)


def load_virtual_station() -> VirtualStation:
    if not C.VIRTUAL_MODEL.is_file():
        raise FileNotFoundError(f"{C.VIRTUAL_MODEL} missing: run --stage fit first")
    return joblib.load(C.VIRTUAL_MODEL)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


@dataclass
class Scored:
    arrays: PanelArrays
    virtual: np.ndarray
    resid: np.ndarray
    z: np.ndarray
    pm10: np.ndarray
    st_causal: np.ndarray
    st_offline: np.ndarray
    oth_med: np.ndarray


def frozen_spatiotemporal(panel: pd.DataFrame, arrays: PanelArrays, *, value_col: str = "pm25") -> tuple[np.ndarray, np.ndarray]:
    """The existing frozen flags (src/forecasting/spatial_quality.py) on the grid."""
    frame = panel.loc[:, ["station_name", "event_time_local", value_col, "pm10", "co", "no2"]].rename(
        columns={value_col: "pm25_ug_m3", "pm10": "pm10_ug_m3", "co": "co_ug_m3", "no2": "no2_ug_m3"}
    )
    scored = score_spatial_quality(frame, stations_frame())
    causal = np.zeros(arrays.pm.shape, dtype=bool)
    offline = np.zeros(arrays.pm.shape, dtype=bool)
    pos = {n: j for j, n in enumerate(arrays.station_names)}
    for name, sub in scored.groupby("station_name"):
        j = pos[str(name)]
        idx = arrays.times.get_indexer(pd.to_datetime(sub["event_time_local"]))
        ok = idx >= 0
        causal[idx[ok], j] = sub["suspect_spatiotemporal_causal"].to_numpy(bool)[ok]
        offline[idx[ok], j] = sub["suspect_spatiotemporal"].to_numpy(bool)[ok]
    return causal, offline


def wide_of(panel: pd.DataFrame, arrays: PanelArrays, col: str) -> np.ndarray:
    w = panel.pivot(index="event_time_local", columns="station_key", values=col)
    w = w.reindex(index=arrays.times, columns=arrays.station_keys)
    return w.to_numpy(dtype=float)


def score_panel(
    panel: pd.DataFrame,
    vs: VirtualStation,
    *,
    value_col: str = "pm25",
    base: Scored | None = None,
    rows: np.ndarray | None = None,
) -> Scored:
    """Virtual, residual and z for every station-hour of ``panel``.

    With ``base`` and ``rows`` (boolean over T), only those hours (and the hour
    after each, whose t-1 input changed) are re-predicted; the rest is copied
    from ``base``. Used for corrupted copies of the test half-year.
    """
    frame = panel.copy()
    if value_col != "pm25":
        frame["pm25"] = frame[value_col]
    arrays = panel_arrays(frame)
    if base is not None and rows is not None:
        touched = rows | np.concatenate([[False], rows[:-1]])
        idx = np.flatnonzero(touched)
        virtual = base.virtual.copy()
        virtual[idx] = vs.predict(arrays, rows=idx)
    else:
        virtual = vs.predict(arrays)
    virtual, resid, z = z_scores(vs, arrays, virtual=virtual)
    if base is not None and rows is not None:
        # The frozen flag reads t-1, t and t+1: rescore a window two days wider.
        idx = np.flatnonzero(rows)
        lo = arrays.times[max(0, idx.min() - 48)]
        hi = arrays.times[min(len(arrays.times) - 1, idx.max() + 48)]
        win = frame[(frame["event_time_local"] >= lo) & (frame["event_time_local"] <= hi)]
        st_c_w, st_o_w = frozen_spatiotemporal(win, arrays)
        inside = np.zeros(len(arrays.times), dtype=bool)
        inside[max(0, idx.min() - 47) : idx.max() + 48] = True  # drop the window's own edge hours
        st_c = np.where(inside[:, None], st_c_w, base.st_causal)
        st_o = np.where(inside[:, None], st_o_w, base.st_offline)
    else:
        st_c, st_o = frozen_spatiotemporal(frame, arrays)
    return Scored(
        arrays=arrays,
        virtual=virtual,
        resid=resid,
        z=z,
        pm10=wide_of(frame, arrays, "pm10"),
        st_causal=st_c,
        st_offline=st_o,
        oth_med=others_median(arrays.pm),
    )


# ---------------------------------------------------------------------------
# Threshold selection on clean validation
# ---------------------------------------------------------------------------


def _pick(grid, counts, budget, *, sensitive_first: bool) -> tuple[Any, bool]:
    ordered = list(zip(grid, counts))
    if not sensitive_first:
        ordered = ordered[::-1]
    for value, n in ordered:
        if n <= budget:
            return value, True
    return ordered[-1][0], False


def select_thresholds(scored: Scored) -> tuple[dict[str, Any], pd.DataFrame]:
    """Apply THRESHOLD_RULE on clean validation (causal mode)."""
    split = split_of(scored.arrays.times)
    val = split == "val"
    n_station_months = C.N_STATIONS * C.EVAL_SPLIT_MONTHS
    budget = {code: C.BUDGET_SHARE[code] * C.BUDGET_EPISODES_PER_STATION_MONTH * n_station_months
              for code in C.BUDGET_SHARE}
    pm, z, virtual = scored.arrays.pm, scored.z, scored.virtual
    observed = np.isfinite(pm)
    rows = []

    def record(code, param, value, mask, extra=None):
        m = mask & observed
        rows.append({
            "detector": code,
            "parameter": param,
            "value": value,
            "val_episodes": count_episodes(m, val),
            "val_episodes_per_station_month": count_episodes(m, val) / n_station_months,
            "val_flagged_hours": int(m[val].sum()),
            "budget_episodes": budget.get(code.split("+")[0], np.nan),
            **(extra or {}),
        })
        return count_episodes(m, val)

    st_alone = record("FROZEN_ST_CAUSAL", "none", 0, scored.st_causal)
    drop_counts, drop_or_counts, up_counts = [], [], []
    for k in C.GRID_K_DROP:
        d, _ = spike_masks(z, pm, virtual, k, np.inf)
        drop_counts.append(record("SPIKE_DROP", "k_drop", k, d))
        drop_or_counts.append(record("SPIKE_DROP+FROZEN_ST_CAUSAL", "k_drop", k, d | scored.st_causal))
    for k in C.GRID_K_UP:
        _, u = spike_masks(z, pm, virtual, np.inf, k)
        up_counts.append(record("SPIKE_UP", "k_up", k, u))
    comp = stuck_components(pm, scored.oth_med)
    stuck_counts = []
    for L in C.GRID_STUCK_L:
        c, _ = stuck_from_components(comp, L)
        stuck_counts.append(record("STUCK", "stuck_hours", L, c))
    drift_counts = []
    for h in C.GRID_CUSUM_H:
        c, _, _, _ = drift_masks(z, h)
        drift_counts.append(record("DRIFT", "cusum_h", h, c))

    k_drop_or, fits_or = _pick(C.GRID_K_DROP, drop_or_counts, budget["SPIKE_DROP"], sensitive_first=True)
    use_or = bool(C.OR_FROZEN_CAUSAL_IF_WITHIN_SHARE and fits_or)
    if use_or:
        k_drop, fits_drop = k_drop_or, True
    else:
        k_drop, fits_drop = _pick(C.GRID_K_DROP, drop_counts, budget["SPIKE_DROP"], sensitive_first=True)
    k_up, fits_up = _pick(C.GRID_K_UP, up_counts, budget["SPIKE_UP"], sensitive_first=True)
    stuck_l, fits_stuck = _pick(C.GRID_STUCK_L, stuck_counts, budget["STUCK"], sensitive_first=True)
    cusum_h, fits_drift = _pick(C.GRID_CUSUM_H, drift_counts, budget["DRIFT"], sensitive_first=True)

    th = Thresholds(k_drop=float(k_drop), k_up=float(k_up), stuck_hours=int(stuck_l),
                    cusum_h=float(cusum_h), or_frozen_causal=use_or)
    masks = run_detectors(pm, virtual, z, th, st_causal=scored.st_causal, st_offline=scored.st_offline,
                          pm10=scored.pm10, oth_med=scored.oth_med)["causal"]
    union = np.zeros(pm.shape, dtype=bool)
    for code in C.ALARM_CODES:
        union |= masks[code]
    selection = {
        "rule": C.THRESHOLD_RULE,
        "budget_episodes": budget,
        "val_station_months": n_station_months,
        "frozen_causal_flag_alone_val_episodes": st_alone,
        "or_frozen_causal": use_or,
        "or_frozen_causal_fits_share": bool(fits_or),
        "fits_share": {"SPIKE_DROP": bool(fits_drop), "SPIKE_UP": bool(fits_up), "STUCK": bool(fits_stuck),
                       "DRIFT": bool(fits_drift)},
        "thresholds": th.as_dict(),
        "secondary_fixed_a_priori": {
            "spike_min_gap_ug": C.SPIKE_MIN_GAP_UG,
            "stuck_tol_ug": C.STUCK_TOL_UG,
            "stuck_others_range_ug": C.STUCK_OTHERS_RANGE_UG,
            "cusum_k": C.CUSUM_K,
            "cusum_clip": C.CUSUM_CLIP,
            "cusum_cap_factor": C.CUSUM_CAP_FACTOR,
            "pm25_gt_pm10_margin_ug": C.PM25_GT_PM10_MARGIN_UG,
        },
        "val_union_alarm_episodes": count_episodes(union, val),
        "val_union_alarm_episodes_per_station_month": count_episodes(union, val) / n_station_months,
        "val_union_alarm_hours": int(union[val].sum()),
        "val_observed_station_hours": int(observed[val].sum()),
    }
    return selection, pd.DataFrame(rows)


def frozen_thresholds(*, check_selection: bool = True) -> Thresholds:
    """Thresholds frozen in constants.py. Refuses to run before they are frozen."""
    if C.FROZEN_THRESHOLDS is None:
        raise RuntimeError(
            "FROZEN_THRESHOLDS is None. Run --stage fit, copy the picked values from "
            "artifacts/quality/threshold_selection.json into src/quality/constants.py, then rerun."
        )
    th = Thresholds(**C.FROZEN_THRESHOLDS)
    if check_selection and C.SELECTION_JSON.is_file():
        picked = json.loads(C.SELECTION_JSON.read_text(encoding="utf-8"))["thresholds"]
        if Thresholds(**picked) != th:
            raise RuntimeError(f"constants.FROZEN_THRESHOLDS {th} differs from the val selection {picked}")
    return th


def detect(scored: Scored, th: Thresholds) -> dict[str, dict[str, np.ndarray]]:
    return run_detectors(
        scored.arrays.pm, scored.virtual, scored.z, th,
        st_causal=scored.st_causal, st_offline=scored.st_offline,
        pm10=scored.pm10, oth_med=scored.oth_med,
    )


def predict_virtual_for(vs: VirtualStation, arrays: PanelArrays, method: str) -> np.ndarray:
    return predict_method(method, arrays, vs.neighbors, vs.models if method == vs.method else {})


def drift_variants_val(scored: Scored, vs: VirtualStation, train_virtual: np.ndarray) -> pd.DataFrame:
    """DRIFT alternatives tried on validation after the hourly CUSUM needed h=500.

    Not used by the monitor; kept so the decision note's numbers are reproducible.
    hourly_recentred: hourly z minus its trailing 28-day median lagged 14 days.
    daily_block: daily mean of clipped z (>= 12 observed hours), standardised by
    the train out-of-fold robust SD, CUSUM per day; the alarm of day d covers day d+1.
    daily_block_recentred: the same after removing a trailing 28-day median lagged 14 days.
    """
    from src.quality.detectors import cusum_stats

    times = scored.arrays.times
    split = split_of(times)
    val = split == "val"
    observed = np.isfinite(scored.arrays.pm)
    rows = []
    zdf = pd.DataFrame(scored.z, index=times)
    base = zdf.rolling(28 * 24, min_periods=7 * 24).median().shift(14 * 24).fillna(0.0).to_numpy()
    for h in C.GRID_CUSUM_H:
        pos, neg = cusum_stats(scored.z - base, h)
        m = ((pos > h) | (neg > h)) & observed
        rows.append({"variant": "hourly_recentred", "h": h, "val_episodes": count_episodes(m, val),
                     "val_alarm_hours": int(m[val].sum())})
    z_train = scored.z.copy()
    train = split == "train"
    z_train[train] = (residual_log(scored.arrays.pm, train_virtual) / vs.scale_array(scored.arrays))[train]
    zc = pd.DataFrame(np.clip(z_train, -C.CUSUM_CLIP, C.CUSUM_CLIP), index=times)
    cnt = zc.notna().resample("D").sum()
    daily = zc.resample("D").mean().where(cnt >= 12)
    dsplit = split_of(daily.index)
    day_of_hour = (times.normalize() - daily.index[0]).days.to_numpy()
    for variant, frame in (
        ("daily_block", daily),
        ("daily_block_recentred", daily - daily.rolling(28, min_periods=7).median().shift(14).fillna(0.0)),
    ):
        tr = frame[dsplit == "train"]
        sd = C.MAD_TO_SD * (tr - tr.median()).abs().median()
        zd = (frame / sd).to_numpy()
        for h in (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 20.0, 30.0):
            pos, neg = cusum_stats(zd, h, clip=np.inf)
            alarm = (pos > h) | (neg > h)
            prev = np.vstack([np.zeros((1, alarm.shape[1]), dtype=bool), alarm[:-1]])
            m = prev[day_of_hour] & observed
            rows.append({"variant": variant, "h": h, "val_episodes": count_episodes(m, val),
                         "val_alarm_hours": int(m[val].sum())})
    out = pd.DataFrame(rows)
    out["val_observed_hours"] = int(observed[val].sum())
    out["val_alarm_hour_share"] = out["val_alarm_hours"] / out["val_observed_hours"]
    return out
