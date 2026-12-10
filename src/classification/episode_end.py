"""H3b (plan v3 §5b): how many hours until a PM2.5 episode ends.

Episode: ``episode_catalog`` (src/classification/onset.py), PM2.5 ≥ 115 µg/m³ for
at least 3 consecutive clock hours; a missing hour breaks the run. The series is
the H1 causal series ``pm25_used`` (artifacts/quality/virtual_series.parquet):
the observed value, or the virtual-station value where the causal detector fired
at that hour. Both are known at t.

Rows. One row per station-hour t inside an episode **once the run has lasted 3
hours at t** (``hours_so_far ≥ 3``). Earlier hours of a run are not rows: at the
first or second hour ≥ 115 nobody knows yet that the run will become an episode,
so keeping them would leak "it lasts at least 3 hours" into the label.

Target. ``remaining_h`` = hours from t to the first hour < 115 (≥ 1). Known
(``event = 1``) only when that hour is observed and lies inside t's split.
Otherwise the row is censored (``event = 0``) and ``time_h`` is the number of
hours after t that are known to be still ≥ 115: the run was cut by a missing
hour or by the end of the split (``censor_reason``). Censored rows are kept;
no error is computed on their unobserved part.

Models.
* ``km``: Kaplan–Meier of the episode duration, one curve per season (of the
  episode start), train episodes only. For a row with d hours so far,
  P(ended within h) = 1 − S(d + h − 1) / S(d − 1).
* ``histgb``: one HistGradientBoostingClassifier per horizon in HORIZONS, label
  "ended within h", trained on train rows whose label is known, with inverse
  probability of censoring weights. The horizon probabilities are forced to be
  non-decreasing (running maximum).
* ``rsf`` (optional, outside the course): scikit-survival RandomSurvivalForest.
  Kept only if it wins on validation by MODEL_RULE.

Quantiles. The probabilities are a CDF F(h) of the remaining time. The model's F
is linearly interpolated between (0, 0) and the HORIZONS knots; KM and RSF are
step functions on every hour. The q-quantile is the first whole hour k in
1..MAX_HORIZON with F(k) ≥ q. If F(MAX_HORIZON) < q the quantile is reported as
"more than MAX_HORIZON" and scored as MAX_HORIZON. Median: q = 0.5; interval:
q = 0.25 and 0.75.

Every rule below was fixed before the first fit and is not changed after the
test half-year is read.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.ensemble import HistGradientBoostingClassifier

from src.classification.block_bootstrap import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, percentile_ci, resample_weights
from src.classification.label_window import PUBLISHED_SPLIT_ENDS, rows_inside_split
from src.classification.onset import episode_catalog
from src.clustering.window_profiles import episode_runs, meteorological_season
from src.forecasting.constants import (
    EPISODE_MIN_HOURS,
    EPISODE_THRESHOLD,
    ML_START,
    SEASON_TO_CODE,
    TEST_END,
    TEST_START,
    TRAIN_END,
    VAL_END,
    VAL_START,
)
from src.forecasting.spatial_calendar import SPATIAL_FEATURES

ROOT = Path(__file__).resolve().parents[2]

# --------------------------------------------------------------------------
# Pre-registered rules
# --------------------------------------------------------------------------
MODEL_VERSION = "v3_episode_end"
THRESHOLD = float(EPISODE_THRESHOLD)  # 115 µg/m³
MIN_HOURS = int(EPISODE_MIN_HOURS)  # 3
CITY_MIN_STATIONS = 6  # dbt var pm25_multi_station_k
# Knots of the discrete-time model. 3/6/12/24 are the plan's horizons; 1, 2 and
# 48 add resolution where most episodes end and a tail.
HORIZONS: tuple[int, ...] = (1, 2, 3, 6, 12, 24, 48)
MAX_HORIZON = HORIZONS[-1]
BRIER_HORIZONS: tuple[int, ...] = (6, 12, 24)
QUANTILES = {"lo": 0.25, "median": 0.5, "hi": 0.75}
WITHIN_HOURS = 3
RANDOM_STATE = 42
HISTGB_PARAMS: dict[str, Any] = {  # same as the locked alert model; not tuned
    "max_depth": 8,
    "max_iter": 200,
    "learning_rate": 0.08,
    "min_samples_leaf": 40,
    "l2_regularization": 0.1,
}
RSF_PARAMS: dict[str, Any] = {
    "n_estimators": 200,
    "min_samples_leaf": 40,
    "max_features": "sqrt",
    "n_jobs": 4,
    "random_state": RANDOM_STATE,
}
RSF_MAX_TRAIN_ROWS = 40_000  # random subsample of train rows (seeded) to bound memory
MODEL_RULE = (
    "Main model = the learned model (histgb, rsf) with the lowest validation mean IPCW "
    "Brier over BRIER_HORIZONS, station-level, each station episode weighted 1; ties "
    "(6 decimals) → histgb. Read on validation only."
)
RISK_RULE = "C-index risk score = mean of P(ended within h) over HORIZONS (higher = ends sooner)."
SPLIT_RANGES = {
    "train": (ML_START, TRAIN_END),
    "val": (VAL_START, VAL_END),
    "test": (TEST_START, TEST_END),
}

# --------------------------------------------------------------------------
# Features (all read at t or earlier) and their groups
# --------------------------------------------------------------------------
GROUP_DURATION = "duration"
GROUP_LEVEL = "level"
GROUP_MOMENTUM = "momentum"
GROUP_WIND = "wind"
GROUP_WEATHER = "weather_other"
GROUP_SPATIAL = "neighbours_upwind"
GROUP_CALENDAR = "calendar"

FEATURE_GROUPS: dict[str, tuple[str, ...]] = {
    GROUP_DURATION: ("hours_so_far",),
    GROUP_LEVEL: (
        "pm25_ug_m3",
        "pm25_gap_to_threshold",
        "peak_so_far",
        "drop_from_peak",
        "pm25_roll_mean_6",
        "pm25_roll_mean_24",
        "station_key",
    ),
    GROUP_MOMENTUM: ("pm25_delta_1", "pm25_delta_3", "pm25_delta_6"),
    GROUP_WIND: (
        "wind_dir_sin",
        "wind_dir_cos",
        "wind_speed_m_s",
        "wind_speed_mean_3h",
        "wind_north_change_3h",
        "wind_north_change_6h",
        "wind_dir_change_3h",
        "wind_dir_change_6h",
    ),
    GROUP_WEATHER: (
        "temperature_c",
        "relative_humidity_pct",
        "rh_change_3h",
        "rain_mm",
        "rain_sum_6h",
    ),
    GROUP_SPATIAL: (
        *SPATIAL_FEATURES,
        "upwind_pm25",
        "upwind_pm25_lag1",
        "upwind_minus_local",
        "upwind_unavailable",
        "upwind_weak_wind",
        "city_n_ge_threshold",
    ),
    GROUP_CALENDAR: ("hour", "month", "season_code"),
}
GROUP_ORDER: tuple[str, ...] = tuple(FEATURE_GROUPS)
FEATURE_COLS: tuple[str, ...] = tuple(c for cols in FEATURE_GROUPS.values() for c in cols)
CATEGORICAL_COLS: tuple[str, ...] = ("station_key",)
GROUP_NAME_VI = {
    GROUP_DURATION: "Số giờ đợt đã kéo dài",
    GROUP_LEVEL: "Mức bụi tại trạm",
    GROUP_MOMENTUM: "Đà tăng giảm",
    GROUP_WIND: "Gió (hướng, tốc độ, đổi hướng)",
    GROUP_WEATHER: "Độ ẩm, mưa, nhiệt độ",
    GROUP_SPATIAL: "Trạm lân cận + đầu gió",
    GROUP_CALENDAR: "Giờ, tháng, mùa",
}
# Short noun phrase for the UI line "lý do chính: …".
GROUP_REASON_VI = {
    GROUP_DURATION: "đợt đã kéo dài bao lâu",
    GROUP_LEVEL: "mức bụi hiện tại ở trạm",
    GROUP_MOMENTUM: "bụi đang tăng hay giảm",
    GROUP_WIND: "gió",
    GROUP_WEATHER: "độ ẩm, mưa, nhiệt độ",
    GROUP_SPATIAL: "bụi ở các trạm xung quanh và đầu gió",
    GROUP_CALENDAR: "giờ trong ngày, mùa",
}
# Per-hour explanation: K background rows (train episode rows of the same station and season).
EXPLAIN_K = 20
EXPLAIN_SEED = 20160701
EXPLAIN_NEGLIGIBLE_H = 0.5

# --------------------------------------------------------------------------
# Round 2: north-west sentinel group (H3a), an ablation on top of FEATURE_COLS
# --------------------------------------------------------------------------
# Plan §7: "trạm gác tây bắc: khí áp tăng, nhiệt độ tụt, gió bắc mạnh ở Trương Gia
# Khẩu, Erenhot". The NW point of each ring (NW_POINT_BY_RING: near = Zhangjiakou,
# far = Erenhot; both rings kept by the H3a ablation) with all its per-point
# columns, plus each ring's NW − Beijing pressure / temperature and the
# strong-north-wind flag at the val-chosen 2.0 m/s. Read at hour t only.
GROUP_SENTINEL = "sentinel_nw"
SENTINEL_RINGS: tuple[str, ...] = ("near", "far")
FEATURE_SETS: tuple[str, ...] = ("base", "sentinel")


def _sentinel_nw_columns() -> tuple[str, ...]:
    from src.regional.constants import NW_POINT_BY_RING
    from src.regional.features import point_columns, ring_columns

    cols: list[str] = []
    for ring in SENTINEL_RINGS:
        cols += point_columns(NW_POINT_BY_RING[ring])
    for ring in SENTINEL_RINGS:
        cols += ring_columns(ring)
    return tuple(cols)


SENTINEL_FEATURE_COLS: tuple[str, ...] = _sentinel_nw_columns()
GROUP_NAME_VI[GROUP_SENTINEL] = "Trạm gác tây bắc (Trương Gia Khẩu, Erenhot)"
GROUP_REASON_VI[GROUP_SENTINEL] = "thời tiết ở trạm gác tây bắc (Trương Gia Khẩu, Erenhot)"
SENTINEL_ADOPT_RULE = (
    "Base = FEATURE_COLS; +sentinel = FEATURE_COLS + SENTINEL_FEATURE_COLS. Same rows, same "
    "censoring curve, same HistGB settings, main family histgb (the current main model). ADOPT "
    "+sentinel only if, on validation, the 95% station-episode bootstrap interval of Δ mean IPCW "
    "Brier at 6/12/24 h (+sentinel − base, the MODEL_RULE metric) is entirely below 0. Otherwise "
    "KEEP_BASE: the deployed model stays and test is not read for +sentinel. C-index and median "
    "absolute error are reported, not used for the decision."
)


def feature_groups_for(feature_set: str = "base") -> dict[str, tuple[str, ...]]:
    if feature_set == "base":
        return dict(FEATURE_GROUPS)
    if feature_set == "sentinel":
        return {**FEATURE_GROUPS, GROUP_SENTINEL: SENTINEL_FEATURE_COLS}
    raise ValueError(f"unknown feature set {feature_set!r}; expected one of {FEATURE_SETS}")


def feature_cols_for(feature_set: str = "base") -> tuple[str, ...]:
    return tuple(c for cols in feature_groups_for(feature_set).values() for c in cols)


def add_sentinel_nw_features(rows: pd.DataFrame, regional: pd.DataFrame, beijing: pd.DataFrame | None) -> pd.DataFrame:
    """Left-join SENTINEL_FEATURE_COLS on ``event_time_local`` (hour t). Rows and order kept."""
    from src.regional.constants import CHOSEN_NORTH_WIND_THRESHOLD_M_S
    from src.regional.features import add_regional_features

    out, group = add_regional_features(
        rows, regional, beijing=beijing, rings=SENTINEL_RINGS,
        north_wind_threshold_m_s=CHOSEN_NORTH_WIND_THRESHOLD_M_S,
    )
    drop = [c for c in group.columns if c not in SENTINEL_FEATURE_COLS]
    return out.drop(columns=drop)


def sentinel_adopt_decision(delta_brier_mean_ci) -> dict[str, Any]:
    """Apply SENTINEL_ADOPT_RULE to the validation CI of Δ mean Brier (+sentinel − base)."""
    below = float(delta_brier_mean_ci[1]) < 0
    return {"decision": "ADOPT_SENTINEL" if below else "KEEP_BASE", "delta_brier_ci_below_zero": bool(below)}


# --------------------------------------------------------------------------
# Panel
# --------------------------------------------------------------------------
def split_of(times) -> pd.Series:
    """train / val / test by the locked chronological split; outside → <NA>."""
    ts = pd.to_datetime(pd.Series(times))
    out = pd.Series(pd.NA, index=ts.index, dtype="string")
    for name, (lo, hi) in SPLIT_RANGES.items():
        out.loc[(ts >= pd.Timestamp(lo)) & (ts <= pd.Timestamp(hi))] = name
    return out


def _angle_diff_deg(a, b) -> np.ndarray:
    """Smallest absolute difference between two directions (0–180°)."""
    d = np.abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float)) % 360.0
    return np.minimum(d, 360.0 - d)


def add_station_history_features(panel: pd.DataFrame) -> pd.DataFrame:
    """Lags, rolling means and weather changes on the full clock of each station (≤ t only).

    ``panel`` must hold every clock hour of every station (missing values as NaN),
    sorted by station then time; shifts are therefore clock lags.
    """
    out = panel.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    g = out.groupby("station_key", sort=False)
    pm = out["pm25_ug_m3"]
    for k in (1, 3, 6):
        out[f"pm25_lag_{k}"] = g["pm25_ug_m3"].shift(k)
    out["pm25_roll_mean_6"] = g["pm25_ug_m3"].transform(lambda s: s.rolling(6, min_periods=1).mean())
    out["pm25_roll_mean_24"] = g["pm25_ug_m3"].transform(lambda s: s.rolling(24, min_periods=1).mean())
    rad = np.radians(out["azimuth_deg"].to_numpy(dtype=float))
    out["wind_dir_sin"] = np.sin(rad)
    out["wind_dir_cos"] = np.cos(rad)
    for k in (3, 6):
        prev_cos = g["wind_dir_cos"].shift(k)
        prev_az = g["azimuth_deg"].shift(k)
        out[f"wind_north_change_{k}h"] = out["wind_dir_cos"] - prev_cos
        out[f"wind_dir_change_{k}h"] = _angle_diff_deg(out["azimuth_deg"], prev_az)
    out["wind_speed_mean_3h"] = g["wind_speed_m_s"].transform(lambda s: s.rolling(3, min_periods=1).mean())
    out["rh_change_3h"] = out["relative_humidity_pct"] - g["relative_humidity_pct"].shift(3)
    out["rain_sum_6h"] = g["rain_mm"].transform(lambda s: s.rolling(6, min_periods=1).sum())
    times = pd.to_datetime(out["event_time_local"])
    out["hour"] = times.dt.hour.astype(int)
    out["month"] = times.dt.month.astype(int)
    out["season_code"] = meteorological_season(out["month"]).map(SEASON_TO_CODE).astype(int)
    above = (pm >= THRESHOLD) & pm.notna()
    out["city_n_ge_threshold"] = above.groupby(out["event_time_local"]).transform("sum").astype(int)
    # Current run of hours ≥ 115 (a missing or lower hour ends it): its length and peak so far.
    prev_above = above.groupby(out["station_key"]).shift(1, fill_value=False).astype(bool)
    run_id = (above & ~prev_above).groupby(out["station_key"]).cumsum()
    run_key = out["station_key"].astype(int) * 1_000_000 + run_id
    out["run_hours"] = np.where(above, out.groupby(run_key).cumcount() + 1, 0).astype(int)
    peak = pm.where(above).groupby(run_key).cummax()
    out["peak_so_far"] = np.where(above, peak, np.nan)
    out["drop_from_peak"] = out["peak_so_far"] - pm
    return out


def load_panel(root: Path = ROOT) -> pd.DataFrame:
    """Every station × clock hour: H1 causal PM2.5, UCI weather, wind direction.

    ``pm25_ug_m3`` is ``pm25_used`` (H1 causal); ``pm25_observed`` is the raw value.
    """
    from src.classification.multi_horizon import load_hourly_weather

    root = Path(root)
    vs = pd.read_parquet(
        root / "artifacts" / "quality" / "virtual_series.parquet",
        columns=["station_key", "event_time_local", "observed_pm25", "pm25_used", "alarm_causal"],
    )
    vs["station_key"] = vs["station_key"].astype(int)
    vs["event_time_local"] = pd.to_datetime(vs["event_time_local"]).astype("datetime64[ns]")
    names = pd.read_csv(root / "data" / "clustering" / "station_cluster_assignment.csv")[["station_key", "station_name"]]
    names["station_key"] = names["station_key"].astype(int)
    names["station_name"] = names["station_name"].astype(str)
    vs = vs.merge(names.drop_duplicates("station_key"), on="station_key", how="left", validate="many_to_one")
    if vs["station_name"].isna().any():
        raise KeyError("station_key without a station_name")
    wx = load_hourly_weather(root / "data" / "raw" / "uci").rename(
        columns={"time": "event_time_local", "wind_dir_deg": "azimuth_deg"}
    )
    wx["event_time_local"] = pd.to_datetime(wx["event_time_local"]).astype("datetime64[ns]")
    wx = wx.drop_duplicates(["station_name", "event_time_local"], keep="last")
    panel = vs.merge(wx, on=["station_name", "event_time_local"], how="left", validate="one_to_one")
    panel = panel.rename(columns={"observed_pm25": "pm25_observed", "alarm_causal": "substituted"})
    panel["pm25_observed"] = panel["pm25_observed"].astype(float)
    panel["pm25_ug_m3"] = panel["pm25_used"].astype(float)
    panel["substituted"] = panel["substituted"].astype(bool)
    return panel.drop(columns=["pm25_used"]).sort_values(["station_key", "event_time_local"]).reset_index(drop=True)


def build_features(panel: pd.DataFrame, stations: pd.DataFrame) -> pd.DataFrame:
    """History features, then neighbours / upwind / gap / momentum via ``add_flip_features``."""
    from src.classification.flip import add_flip_features

    out = add_station_history_features(panel)
    wind = out.loc[:, ["station_name", "event_time_local", "azimuth_deg"]].copy()
    # add_upwind_features merges azimuth_deg from ``wind`` and drops it again.
    out = add_flip_features(out.drop(columns=["azimuth_deg"]), stations, wind)
    return out


# --------------------------------------------------------------------------
# Episodes and rows
# --------------------------------------------------------------------------
def station_episodes(panel: pd.DataFrame) -> pd.DataFrame:
    """``episode_catalog`` plus how each episode stops: an observed hour < 115 or not.

    ``end_time`` is the first hour after the run. ``ended_observed`` is True when
    PM2.5 at ``end_time`` is a finite number (then < 115 by construction).
    """
    cat = episode_catalog(panel.loc[:, ["station_key", "event_time_local", "pm25_ug_m3"]])
    if cat.empty:
        return cat.assign(end_time=pd.Series(dtype="datetime64[ns]"), ended_observed=pd.Series(dtype=bool))
    cat = cat.copy()
    cat["start_time"] = pd.to_datetime(cat["start_time"]).astype("datetime64[ns]")
    cat["end_time"] = cat["start_time"] + pd.to_timedelta(cat["duration_hours"].astype(int), unit="h")
    look = panel.loc[:, ["station_key", "event_time_local", "pm25_ug_m3"]].rename(
        columns={"event_time_local": "end_time", "pm25_ug_m3": "pm25_at_end"}
    )
    cat = cat.merge(look, on=["station_key", "end_time"], how="left")
    cat["ended_observed"] = np.isfinite(cat["pm25_at_end"].to_numpy(dtype=float))
    cat = cat.sort_values(["station_key", "start_time"]).reset_index(drop=True)
    cat["episode_id"] = [
        f"{int(k):02d}_{pd.Timestamp(t):%Y%m%d%H}" for k, t in zip(cat["station_key"], cat["start_time"])
    ]
    return cat


def city_episodes(panel: pd.DataFrame, k: int = CITY_MIN_STATIONS) -> pd.DataFrame:
    """Runs of ≥ MIN_HOURS hours with at least k stations ≥ 115 at the same hour."""
    above = (panel["pm25_ug_m3"] >= THRESHOLD) & panel["pm25_ug_m3"].notna()
    count = above.groupby(panel["event_time_local"]).sum()
    frame = pd.DataFrame(
        {"station_key": 0, "event_time_local": pd.to_datetime(count.index), "pm25_ug_m3": count.to_numpy(dtype=float)}
    )
    runs = episode_runs(frame, threshold=float(k), min_hours=MIN_HOURS)
    if runs.empty:
        return pd.DataFrame(columns=["city_episode_id", "start_time", "duration_hours", "end_time"])
    runs = runs.drop(columns=["station_key"]).sort_values("start_time").reset_index(drop=True)
    runs["start_time"] = pd.to_datetime(runs["start_time"]).astype("datetime64[ns]")
    runs["end_time"] = runs["start_time"] + pd.to_timedelta(runs["duration_hours"].astype(int), unit="h")
    runs["city_episode_id"] = [f"city_{pd.Timestamp(t):%Y%m%d%H}" for t in runs["start_time"]]
    return runs


def episode_rows(episodes: pd.DataFrame) -> pd.DataFrame:
    """One row per hour t of an episode with hours_so_far ≥ MIN_HOURS, labelled with censoring.

    Columns: station_key, event_time_local, episode_id, episode_start, hours_so_far,
    split, event (1 = end observed inside the split), time_h (remaining hours when
    event = 1; else hours known to be still ≥ 115), remaining_h (NaN when censored),
    censor_reason (missing / split_end / <NA>), label_deadline.
    """
    recs = []
    for e in episodes.itertuples(index=False):
        d_total = int(e.duration_hours)
        ks = np.arange(MIN_HOURS - 1, d_total)  # offset from start; hours_so_far = k + 1
        recs.append(
            pd.DataFrame(
                {
                    "station_key": int(e.station_key),
                    "episode_id": e.episode_id,
                    "episode_start": pd.Timestamp(e.start_time),
                    "event_time_local": pd.Timestamp(e.start_time) + pd.to_timedelta(ks, unit="h"),
                    "hours_so_far": ks + 1,
                    "_true_remaining": d_total - ks,
                    "_end_time": pd.Timestamp(e.end_time),
                    "_ended_observed": bool(e.ended_observed),
                    "episode_season": e.season,
                }
            )
        )
    if not recs:
        raise ValueError("no episode rows")
    rows = pd.concat(recs, ignore_index=True)
    rows["event_time_local"] = rows["event_time_local"].astype("datetime64[ns]")
    rows["split"] = split_of(rows["event_time_local"]).to_numpy()
    rows = rows.loc[rows["split"].notna()].reset_index(drop=True)
    inside = rows_inside_split(
        rows["event_time_local"], rows["split"].astype(str), PUBLISHED_SPLIT_ENDS, label_hours=1, deadline=rows["_end_time"]
    ).to_numpy()
    event = inside & rows["_ended_observed"].to_numpy()
    split_end = rows["split"].astype(str).map({k: pd.Timestamp(v) for k, v in PUBLISHED_SPLIT_ENDS.items()})
    to_split_end = ((split_end - rows["event_time_local"]) / pd.Timedelta(hours=1)).to_numpy(dtype=float)
    last_in_run = rows["_true_remaining"].to_numpy(dtype=float) - 1.0  # hours after t still ≥ 115
    known_ongoing = np.minimum(last_in_run, to_split_end)
    rows["event"] = event.astype(int)
    rows["time_h"] = np.where(event, rows["_true_remaining"].to_numpy(dtype=float), known_ongoing).astype(int)
    rows["remaining_h"] = np.where(event, rows["_true_remaining"].to_numpy(dtype=float), np.nan)
    reason = np.where(event, None, np.where(~inside, "split_end", "missing"))
    rows["censor_reason"] = pd.Series(reason, dtype="string")
    rows["label_deadline"] = np.where(event, rows["_end_time"], rows["event_time_local"] + pd.to_timedelta(rows["time_h"], unit="h"))
    rows["label_deadline"] = pd.to_datetime(rows["label_deadline"])
    return rows.drop(columns=["_true_remaining", "_end_time", "_ended_observed"])


def attach_city_episode(rows: pd.DataFrame, city: pd.DataFrame) -> pd.Series:
    """City episode id for every row whose hour t lies inside a city episode, else <NA>."""
    out = pd.Series(pd.NA, index=rows.index, dtype="string")
    if city.empty:
        return out
    starts = pd.to_datetime(city["start_time"]).to_numpy(dtype="datetime64[ns]")
    ends = pd.to_datetime(city["end_time"]).to_numpy(dtype="datetime64[ns]")
    t = pd.to_datetime(rows["event_time_local"]).to_numpy(dtype="datetime64[ns]")
    pos = np.searchsorted(starts, t, side="right") - 1
    ok = (pos >= 0) & (t < ends[np.clip(pos, 0, None)])
    ids = city["city_episode_id"].to_numpy()
    out.loc[ok] = ids[pos[ok]]
    return out


def horizon_label(event, time_h, h: int) -> np.ndarray:
    """1 = ended within h, 0 = still ≥ 115 after h hours, NaN = censored before h."""
    ev = np.asarray(event, dtype=int)
    t = np.asarray(time_h, dtype=float)
    y = np.full(len(t), np.nan)
    y[(ev == 1) & (t <= h)] = 1.0
    y[t > h] = 0.0
    y[(ev == 0) & (t >= h)] = 0.0
    return y


# --------------------------------------------------------------------------
# Kaplan–Meier
# --------------------------------------------------------------------------
def km_curve(durations, observed, max_t: int) -> np.ndarray:
    """S[u] = P(X > u) for u = 0..max_t, integer durations ≥ 1. Censored at c means X > c."""
    d = np.asarray(durations, dtype=int)
    o = np.asarray(observed, dtype=bool)
    if len(d) and d.min() < 0:
        raise ValueError("durations must be ≥ 0")
    top = max(int(max_t), int(d.max()) if len(d) else 0)
    leave = np.bincount(d, minlength=top + 1)
    deaths = np.bincount(d[o], minlength=top + 1)
    at_risk = len(d) - np.concatenate([[0], np.cumsum(leave)[:-1]])
    with np.errstate(invalid="ignore", divide="ignore"):
        hazard = np.where(at_risk > 0, deaths / np.maximum(at_risk, 1), 0.0)
    s = np.cumprod(1.0 - hazard)
    return s[: max_t + 1]


def fit_km_by_season(episodes: pd.DataFrame, split_end: str = TRAIN_END, max_t: int = 400) -> dict[str, np.ndarray]:
    """One duration curve per season from episodes that start on or before ``split_end``.

    A run cut by a missing hour or by ``split_end`` is censored at the hours it was seen.
    """
    end = pd.Timestamp(split_end)
    ep = episodes.loc[(pd.to_datetime(episodes["start_time"]) >= pd.Timestamp(ML_START)) & (pd.to_datetime(episodes["start_time"]) <= end)]
    seen = ((end - pd.to_datetime(ep["start_time"])) / pd.Timedelta(hours=1)).to_numpy() + 1
    dur = np.minimum(ep["duration_hours"].to_numpy(dtype=int), seen.astype(int))
    obs = ep["ended_observed"].to_numpy(dtype=bool) & (pd.to_datetime(ep["end_time"]) <= end).to_numpy()
    curves = {"all": km_curve(dur, obs, max_t)}
    for season in ("winter", "spring", "summer", "autumn"):
        m = (ep["season"].astype(str) == season).to_numpy()
        curves[season] = km_curve(dur[m], obs[m], max_t) if m.any() else curves["all"]
    return curves


def km_cdf(curves: Mapping[str, np.ndarray], season, hours_so_far, grid: Sequence[int]) -> np.ndarray:
    """P(remaining ≤ h | d hours so far) = 1 − S(d + h − 1) / S(d − 1), one column per h in grid."""
    seasons = np.asarray(season).astype(str)
    d = np.asarray(hours_so_far, dtype=int)
    out = np.zeros((len(d), len(grid)))
    for name in np.unique(seasons):
        s = curves.get(name, curves["all"])
        m = seasons == name
        top = len(s) - 1
        base = s[np.clip(d[m] - 1, 0, top)]
        for j, h in enumerate(grid):
            later = s[np.clip(d[m] + h - 1, 0, top)]
            with np.errstate(invalid="ignore", divide="ignore"):
                out[m, j] = np.where(base > 0, 1.0 - later / np.maximum(base, 1e-300), 1.0)
    return np.clip(out, 0.0, 1.0)


def censoring_curve(rows: pd.DataFrame, max_t: int = MAX_HORIZON + 1) -> np.ndarray:
    """G[u] = P(C > u) on the remaining-time scale (KM with censoring as the event)."""
    return km_curve(rows["time_h"].to_numpy(dtype=int), rows["event"].to_numpy(dtype=int) == 0, max_t)


def ipcw_weight(g: np.ndarray, event, time_h, h: int) -> np.ndarray:
    """1 / P(C ≥ min(T, h)) for rows whose label at h is known, 0 otherwise."""
    y = horizon_label(event, time_h, h)
    t = np.asarray(time_h, dtype=int)
    at = np.where(y == 1, t, h)
    gv = g[np.clip(at - 1, 0, len(g) - 1)]
    w = np.where(np.isfinite(y), 1.0 / np.maximum(gv, 1e-6), 0.0)
    return w


# --------------------------------------------------------------------------
# Discrete-time model
# --------------------------------------------------------------------------
def feature_frame(df: pd.DataFrame, cols: Sequence[str] = FEATURE_COLS) -> pd.DataFrame:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise KeyError(f"missing feature columns: {missing}")
    x = df.loc[:, list(cols)].astype(float).reset_index(drop=True)
    for c in CATEGORICAL_COLS:
        if c in x.columns:
            x[c] = x[c].astype(int)
    return x


def make_histgb(cols: Sequence[str] = FEATURE_COLS) -> HistGradientBoostingClassifier:
    cols = list(cols)
    cat = [cols.index(c) for c in CATEGORICAL_COLS if c in cols]
    return HistGradientBoostingClassifier(**HISTGB_PARAMS, random_state=RANDOM_STATE, categorical_features=cat or None)


def fit_horizon_models(train: pd.DataFrame, g: np.ndarray, cols: Sequence[str] = FEATURE_COLS) -> dict[int, Any]:
    """One classifier per horizon on train rows whose label is known, IPCW-weighted."""
    x_all = feature_frame(train, cols)
    models = {}
    for h in HORIZONS:
        y = horizon_label(train["event"], train["time_h"], h)
        known = np.isfinite(y)
        w = ipcw_weight(g, train["event"], train["time_h"], h)[known]
        est = make_histgb(cols)
        est.fit(x_all.loc[known], y[known].astype(int), sample_weight=w)
        models[h] = est
    return models


def monotone(p: np.ndarray) -> np.ndarray:
    """Running maximum across horizons (columns in increasing horizon order)."""
    return np.maximum.accumulate(np.clip(np.asarray(p, dtype=float), 0.0, 1.0), axis=1)


def predict_cdf(models: Mapping[int, Any], df_or_x: pd.DataFrame, cols: Sequence[str] = FEATURE_COLS) -> np.ndarray:
    x = df_or_x if list(df_or_x.columns) == list(cols) else feature_frame(df_or_x, cols)
    raw = np.column_stack([_proba_one(models[h], x) for h in HORIZONS])
    return monotone(raw)


def _proba_one(est, x: pd.DataFrame) -> np.ndarray:
    classes = list(est.classes_)
    if 1 not in classes:
        return np.zeros(len(x))
    return est.predict_proba(x)[:, classes.index(1)]


def interpolate_cdf(p_knots: np.ndarray, knots: Sequence[int] = HORIZONS, max_t: int = MAX_HORIZON) -> np.ndarray:
    """F(k) for k = 1..max_t by linear interpolation through (0, 0) and the knots."""
    xs = np.concatenate([[0.0], np.asarray(knots, dtype=float)])
    grid = np.arange(1, max_t + 1, dtype=float)
    p = np.asarray(p_knots, dtype=float)
    full = np.concatenate([np.zeros((len(p), 1)), p], axis=1)
    idx = np.searchsorted(xs, grid, side="right") - 1
    idx = np.clip(idx, 0, len(xs) - 2)
    x0, x1 = xs[idx], xs[idx + 1]
    frac = (grid - x0) / (x1 - x0)
    return full[:, idx] + (full[:, idx + 1] - full[:, idx]) * frac


def quantile_hours(cdf_hourly: np.ndarray, q: float) -> tuple[np.ndarray, np.ndarray]:
    """(first k in 1..max_t with F(k) ≥ q, beyond flag). Beyond rows get max_t."""
    f = np.asarray(cdf_hourly, dtype=float)
    hit = f >= q - 1e-12
    beyond = ~hit.any(axis=1)
    k = np.argmax(hit, axis=1) + 1
    k[beyond] = f.shape[1]
    return k.astype(int), beyond


def restricted_mean(cdf_hourly: np.ndarray) -> np.ndarray:
    """Expected remaining hours capped at max_t: Σ_{k=1..max_t} P(T ≥ k) = 1 + Σ_{k=1..max_t−1} (1 − F(k))."""
    f = np.asarray(cdf_hourly, dtype=float)
    return 1.0 + (1.0 - f[:, :-1]).sum(axis=1)


def summarize_cdf(cdf_hourly: np.ndarray) -> dict[str, np.ndarray]:
    out = {}
    for name, q in QUANTILES.items():
        k, beyond = quantile_hours(cdf_hourly, q)
        out[f"pred_{name}_h"] = k
        out[f"pred_{name}_beyond"] = beyond
    out["pred_mean_h"] = restricted_mean(cdf_hourly)
    return out


def knots_from_hourly(cdf_hourly: np.ndarray, knots: Sequence[int] = HORIZONS) -> np.ndarray:
    return np.asarray(cdf_hourly)[:, [h - 1 for h in knots]]


def risk_score(p_knots: np.ndarray) -> np.ndarray:
    return np.asarray(p_knots, dtype=float).mean(axis=1)


# --------------------------------------------------------------------------
# Metrics (weighted, with unit-level bootstrap)
# --------------------------------------------------------------------------
def unit_weights(units) -> np.ndarray:
    """Each unit (episode) gets total weight 1, split evenly over its rows."""
    u = pd.Series(units).astype(str)
    return (1.0 / u.map(u.value_counts())).to_numpy(dtype=float)


def brier_terms(p_h, event, time_h, h: int, g: np.ndarray) -> np.ndarray:
    """Per-row IPCW Brier term at h (Graf et al.): 0 where censored before h."""
    y = horizon_label(event, time_h, h)
    w = ipcw_weight(g, event, time_h, h)
    p = np.asarray(p_h, dtype=float)
    return np.where(np.isfinite(y), w * (np.nan_to_num(y) - p) ** 2, 0.0)


def concordance_unit_sums(
    time_h, event, risk, row_w, unit_codes, n_units: int, *, chunk: int = 1500
) -> tuple[np.ndarray, np.ndarray]:
    """Harrell's C pieces summed per (unit_i, unit_j): concordant weight and comparable weight.

    Pair (i, j) is comparable when i's end was observed and i ended first
    (time_i < time_j, or equal times with j censored). Concordant when risk_i >
    risk_j; ties in risk count one half. Pair weight = row_w_i · row_w_j.
    """
    t = np.asarray(time_h, dtype=float)
    e = np.asarray(event, dtype=int) == 1
    r = np.asarray(risk, dtype=float)
    w = np.asarray(row_w, dtype=float)
    u = np.asarray(unit_codes, dtype=int)
    n = len(t)
    onehot_t = sparse.csr_matrix((w, (u, np.arange(n))), shape=(n_units, n))  # U × n, weights w_j
    num = np.zeros((n_units, n_units))
    den = np.zeros((n_units, n_units))
    idx_e = np.flatnonzero(e)
    for start in range(0, len(idx_e), chunk):
        ii = idx_e[start : start + chunk]
        ti = t[ii][:, None]
        comp = (ti < t[None, :]) | ((ti == t[None, :]) & ~e[None, :])
        ri = r[ii][:, None]
        conc = comp * ((ri > r[None, :]) + 0.5 * (ri == r[None, :]))
        left_t = sparse.csr_matrix((w[ii], (u[ii], np.arange(len(ii)))), shape=(n_units, len(ii)))
        den += left_t @ np.asarray(onehot_t @ comp.T.astype(float)).T
        num += left_t @ np.asarray(onehot_t @ conc.T).T
    return num, den


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    m = weights > 0
    if not m.any():
        return float("nan")
    v = values[m]
    w = weights[m]
    order = np.argsort(v, kind="stable")
    cw = np.cumsum(w[order])
    return float(v[order][np.searchsorted(cw, 0.5 * cw[-1])])


def score_table(
    rows: pd.DataFrame,
    preds: Mapping[str, Mapping[str, np.ndarray]],
    g: np.ndarray,
    unit_col: str,
    *,
    baseline: str = "km",
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Point value and unit-bootstrap 95% CI of every metric, per model and model − baseline.

    ``preds[name]`` holds ``p_knots`` (n × len(HORIZONS)) and ``pred_median_h``.
    Rows with a null ``unit_col`` are left out. Each unit has total weight 1.
    """
    keep = rows[unit_col].notna().to_numpy()
    sub = rows.loc[keep].reset_index(drop=True)
    codes, uniques = pd.factorize(sub[unit_col].astype(str), sort=True)
    n_units = len(uniques)
    w = unit_weights(sub[unit_col])
    ev = sub["event"].to_numpy(dtype=int)
    th = sub["time_h"].to_numpy(dtype=int)
    rem = sub["remaining_h"].to_numpy(dtype=float)
    boot_w = resample_weights(n_units, n_resamples, seed).astype(float)  # (B, U)
    mult_rows = boot_w[:, codes]  # (B, n)

    def unit_sum(values):
        return np.bincount(codes, weights=np.asarray(values, dtype=float), minlength=n_units)

    per_model: dict[str, dict[str, np.ndarray]] = {}
    point: dict[str, dict[str, float]] = {}
    for name, pr in preds.items():
        pk = np.asarray(pr["p_knots"])[keep]
        med = np.asarray(pr["pred_median_h"], dtype=float)[keep]
        res: dict[str, np.ndarray] = {}
        pt: dict[str, float] = {}
        den_w = unit_sum(w)
        for h in BRIER_HORIZONS:
            j = HORIZONS.index(h)
            terms = brier_terms(pk[:, j], ev, th, h, g)
            num_u = unit_sum(w * terms)
            res[f"brier_{h}h"] = (boot_w @ num_u) / (boot_w @ den_w)
            pt[f"brier_{h}h"] = float(num_u.sum() / den_w.sum())
        res["brier_mean"] = np.mean([res[f"brier_{h}h"] for h in BRIER_HORIZONS], axis=0)
        pt["brier_mean"] = float(np.mean([pt[f"brier_{h}h"] for h in BRIER_HORIZONS]))
        num, den = concordance_unit_sums(th, ev, risk_score(pk), w, codes, n_units)
        res["c_index"] = np.einsum("bu,uv,bv->b", boot_w, num, boot_w) / np.einsum("bu,uv,bv->b", boot_w, den, boot_w)
        pt["c_index"] = float(num.sum() / den.sum())
        obs = ev == 1
        err = np.abs(med - rem)
        within = (err <= WITHIN_HOURS).astype(float)
        wo = np.where(obs, w, 0.0)
        res["within_3h"] = (boot_w @ unit_sum(wo * within)) / (boot_w @ unit_sum(wo))
        pt["within_3h"] = float((wo * within).sum() / wo.sum())
        err_o = np.where(obs, err, 0.0)
        res["median_abs_error_h"] = np.array([_weighted_median(err_o, wo * mult_rows[b]) for b in range(n_resamples)])
        pt["median_abs_error_h"] = _weighted_median(err_o, wo)
        per_model[name] = res
        point[name] = pt
    out_models = {
        name: {m: {"point": point[name][m], "ci": list(percentile_ci(per_model[name][m]))} for m in point[name]}
        for name in preds
    }
    diffs = {}
    for name in preds:
        if name == baseline or baseline not in preds:
            continue
        diffs[f"{name}_minus_{baseline}"] = {
            m: {
                "point": point[name][m] - point[baseline][m],
                "ci": list(percentile_ci(per_model[name][m] - per_model[baseline][m])),
            }
            for m in point[name]
        }
    return {
        "unit": unit_col,
        "n_units": int(n_units),
        "n_rows": int(len(sub)),
        "n_rows_end_observed": int(ev.sum()),
        "n_units_with_censored_rows": int(pd.Series(ev == 0).groupby(codes).any().sum()),
        "n_resamples": int(n_resamples),
        "seed": int(seed),
        "ci_method": "percentile, resampling whole units (episodes) with replacement",
        "models": out_models,
        "differences": diffs,
    }


def point_scores(rows: pd.DataFrame, pred: Mapping[str, np.ndarray], g: np.ndarray, unit_col: str) -> dict[str, float]:
    """Point metrics only (no bootstrap). Used for validation choices and per-station tables."""
    keep = rows[unit_col].notna().to_numpy()
    sub = rows.loc[keep].reset_index(drop=True)
    codes, uniques = pd.factorize(sub[unit_col].astype(str), sort=True)
    w = unit_weights(sub[unit_col])
    ev = sub["event"].to_numpy(dtype=int)
    th = sub["time_h"].to_numpy(dtype=int)
    pk = np.asarray(pred["p_knots"])[keep]
    out: dict[str, float] = {}
    for h in BRIER_HORIZONS:
        out[f"brier_{h}h"] = float((w * brier_terms(pk[:, HORIZONS.index(h)], ev, th, h, g)).sum() / w.sum())
    out["brier_mean"] = float(np.mean([out[f"brier_{h}h"] for h in BRIER_HORIZONS]))
    num, den = concordance_unit_sums(th, ev, risk_score(pk), w, codes, len(uniques))
    out["c_index"] = float(num.sum() / den.sum()) if den.sum() > 0 else float("nan")
    if "pred_median_h" in pred:
        med = np.asarray(pred["pred_median_h"], dtype=float)[keep]
        rem = sub["remaining_h"].to_numpy(dtype=float)
        obs = ev == 1
        wo = np.where(obs, w, 0.0)
        err = np.where(obs, np.abs(med - rem), 0.0)
        out["median_abs_error_h"] = _weighted_median(err, wo)
        out["within_3h"] = float((wo * (err <= WITHIN_HOURS)).sum() / wo.sum()) if wo.sum() > 0 else float("nan")
    return out


def choose_model(val_brier: Mapping[str, float]) -> str:
    """MODEL_RULE: lowest validation mean Brier; ties → histgb."""
    order = ("histgb", "rsf")
    ranked = sorted((m for m in order if m in val_brier), key=lambda m: (round(float(val_brier[m]), 6), order.index(m)))
    if not ranked:
        raise ValueError("no learned model scored")
    return ranked[0]


# --------------------------------------------------------------------------
# Per-hour reason
# --------------------------------------------------------------------------
def sample_background(train_rows: pd.DataFrame, k: int = EXPLAIN_K, seed: int = EXPLAIN_SEED) -> dict[tuple[int, int], np.ndarray]:
    """Row indices of K train rows per (station_key, season_code)."""
    rng = np.random.default_rng(seed)
    out = {}
    for (st, se), grp in train_rows.groupby(["station_key", "season_code"], sort=True):
        idx = grp.index.to_numpy()
        out[(int(st), int(se))] = rng.choice(idx, size=min(k, len(idx)), replace=len(idx) < k)
    return out


def group_contributions(
    predict_mean,
    x: pd.DataFrame,
    keys: pd.DataFrame,
    background_x: pd.DataFrame,
    background_idx: Mapping[tuple[int, int], np.ndarray],
    groups: Mapping[str, Sequence[str]] = FEATURE_GROUPS,
) -> pd.DataFrame:
    """c_g(x) = m(x) − mean_k m(x with group g from background row k), in hours.

    ``predict_mean`` maps a feature frame to expected remaining hours. Background rows
    come from the same station and season. Station identity is never swapped.
    Contributions are not additive.
    """
    x = x.reset_index(drop=True)
    base = predict_mean(x)
    out = {"m_x": base}
    st = keys["station_key"].to_numpy(dtype=int)
    se = keys["season_code"].to_numpy(dtype=int)
    for group, cols in groups.items():
        cols = [c for c in cols if c not in CATEGORICAL_COLS]
        if not cols:
            continue
        typical = np.zeros(len(x))
        for (s1, s2), bg in background_idx.items():
            m = np.flatnonzero((st == s1) & (se == s2))
            if len(m) == 0:
                continue
            block = x.iloc[np.repeat(m, len(bg))].reset_index(drop=True)
            donor = background_x.loc[np.tile(bg, len(m)), cols].reset_index(drop=True)
            block.loc[:, cols] = donor.to_numpy()
            vals = predict_mean(block).reshape(len(m), len(bg)).mean(axis=1)
            typical[m] = vals
        out[group] = base - typical
    return pd.DataFrame(out)


def reason_vi(group: str, contribution_h: float) -> str:
    """Plain Vietnamese reason: which group, and whether it lengthens or shortens the episode."""
    name = GROUP_REASON_VI[group]
    if abs(contribution_h) < EXPLAIN_NEGLIGIBLE_H:
        return f"{name} (ảnh hưởng nhỏ, dưới {EXPLAIN_NEGLIGIBLE_H:g} giờ)"
    hours = f"{abs(contribution_h):.1f}".replace(".", ",")
    verb = "kéo dài thêm" if contribution_h > 0 else "rút ngắn"
    # Compared with a typical episode hour of the same station and season (see group_contributions).
    return f"{name} ({verb} khoảng {hours} giờ)"


__all__ = [
    "BRIER_HORIZONS",
    "FEATURE_COLS",
    "FEATURE_GROUPS",
    "HORIZONS",
    "MODEL_RULE",
    "attach_city_episode",
    "build_features",
    "city_episodes",
    "episode_rows",
    "fit_horizon_models",
    "fit_km_by_season",
    "horizon_label",
    "interpolate_cdf",
    "km_cdf",
    "km_curve",
    "load_panel",
    "monotone",
    "predict_cdf",
    "quantile_hours",
    "score_table",
    "station_episodes",
]
