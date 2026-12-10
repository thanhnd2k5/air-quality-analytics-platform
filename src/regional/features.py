"""H3a features: weather at sentinel points outside Beijing, read at hour t only.

Every column for origin hour t is built from sentinel hours ≤ t and Beijing
hours ≤ t. Nothing after t is read.

Missing data policy (no silent fill):
- Sentinel series are placed on a complete hourly grid. A missing hour stays
  NaN; no forward or backward fill.
- A change over k hours is value(t) − value(t−k) on that grid, so it is NaN
  when either end is missing (not taken from the nearest row).
- The Beijing reference is the mean over the 12 UCI stations present at hour
  t. It is NaN only when all 12 are missing at t. This is an average over the
  stations that reported, not a fill from another hour.
- The strong-north-wind flag is NaN when speed or direction is missing.
- A matrix hour with no sentinel row gets NaN in every sentinel column.

Times are local wall-clock hours (Asia/Shanghai, no DST since 1991), naive, to
match ``event_time_local`` in the feature matrix. Tz-aware input is converted
to Asia/Shanghai first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, NamedTuple, Sequence

import numpy as np
import pandas as pd

from src.regional.constants import (
    CHANGE_HOURS,
    CHANGE_VARS,
    DEFAULT_NORTH_WIND_THRESHOLD_M_S,
    FETCH_TIMEZONE,
    GROUP_NAME,
    NORTH_SECTOR_FROM_DEG,
    NORTH_SECTOR_TO_DEG,
    NW_POINT_BY_RING,
    POINT_VALUE_VARS,
    RINGS,
    SENTINEL_POINTS,
)

PREFIX = "rg"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGIONAL_PARQUET = ROOT / "data" / "external" / "regional" / "regional_weather.parquet"
DEFAULT_UCI_DIR = ROOT / "data" / "raw" / "uci"

BJ_PRESSURE = "bj_pressure_hpa"
BJ_TEMPERATURE = "bj_temperature_c"


class FeatureGroup(NamedTuple):
    name: str
    columns: tuple[str, ...]
    rings: tuple[str, ...]


# ---------------------------------------------------------------- helpers


def to_local_naive(times) -> pd.Series:
    """Naive local wall-clock hours. Tz-aware values are converted to Asia/Shanghai."""
    ts = pd.to_datetime(pd.Series(times))
    if ts.dt.tz is not None:
        ts = ts.dt.tz_convert(FETCH_TIMEZONE).dt.tz_localize(None)
    return ts


def wind_uv(speed, direction_deg) -> tuple[np.ndarray, np.ndarray]:
    """Meteorological convention: direction is where the wind comes FROM.

    u > 0 blows toward the east, v > 0 toward the north. A north wind
    (from 0°) gives v < 0.
    """
    s = np.asarray(speed, dtype=float)
    d = np.radians(np.asarray(direction_deg, dtype=float))
    return -s * np.sin(d), -s * np.cos(d)


def north_wind_flag(speed, direction_deg, threshold_m_s: float) -> np.ndarray:
    """1.0 when direction is in 270–360° or 0–30° and speed ≥ threshold; NaN if either is missing."""
    s = np.asarray(speed, dtype=float)
    d = np.mod(np.asarray(direction_deg, dtype=float), 360.0)
    in_sector = (d >= NORTH_SECTOR_FROM_DEG) | (d <= NORTH_SECTOR_TO_DEG)
    out = (in_sector & (s >= threshold_m_s)).astype(float)
    out[~(np.isfinite(s) & np.isfinite(d))] = np.nan
    return out


def _points(rings: Iterable[str]):
    rings = tuple(rings)
    bad = [r for r in rings if r not in RINGS]
    if bad:
        raise ValueError(f"unknown ring(s) {bad}; expected a subset of {RINGS}")
    return [p for p in SENTINEL_POINTS if p.ring in rings]


def point_columns(code: str) -> list[str]:
    cols = [f"{PREFIX}_{code}_{v}" for v in POINT_VALUE_VARS]
    cols += [f"{PREFIX}_{code}_{v}_chg_{k}h" for v in CHANGE_VARS for k in CHANGE_HOURS]
    return cols


def ring_columns(ring: str) -> list[str]:
    return [
        f"{PREFIX}_{ring}_nw_pressure_minus_bj",
        f"{PREFIX}_{ring}_nw_temperature_minus_bj",
        f"{PREFIX}_{ring}_nw_north_wind_strong",
    ]


def regional_feature_columns(rings: Sequence[str] = RINGS) -> tuple[str, ...]:
    cols: list[str] = []
    for p in _points(rings):
        cols += point_columns(p.code)
    for ring in rings:
        cols += ring_columns(ring)
    return tuple(cols)


# ---------------------------------------------------------------- loaders


def load_regional_weather(path: Path | str = DEFAULT_REGIONAL_PARQUET) -> pd.DataFrame:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"{path} missing — run scripts/fetch_regional_weather.py first")
    frame = pd.read_parquet(path)
    frame["event_time_local"] = to_local_naive(frame["event_time_local"])
    return frame


def load_beijing_reference(uci_dir: Path | str = DEFAULT_UCI_DIR) -> pd.DataFrame:
    """Hourly city mean of station pressure (PRES, hPa) and temperature (TEMP, °C).

    Same UCI station weather the feature matrix is built from. Mean over the
    stations present at that hour; NaN only when all are missing.
    """
    files = sorted(Path(uci_dir).glob("PRSA_Data_*.csv"))
    if not files:
        raise FileNotFoundError(f"no UCI PRSA files in {uci_dir}")
    parts = []
    for f in files:
        raw = pd.read_csv(f, usecols=["year", "month", "day", "hour", "TEMP", "PRES"])
        raw["event_time_local"] = pd.to_datetime(raw[["year", "month", "day", "hour"]])
        parts.append(raw[["event_time_local", "TEMP", "PRES"]])
    allst = pd.concat(parts, ignore_index=True)
    ref = allst.groupby("event_time_local", sort=True)[["PRES", "TEMP"]].mean()
    ref = ref.rename(columns={"PRES": BJ_PRESSURE, "TEMP": BJ_TEMPERATURE}).reset_index()
    return ref


# ---------------------------------------------------------------- panel


def _hourly_grid(times: pd.Series) -> pd.DatetimeIndex:
    if (times.dt.floor("h") != times).any():
        raise ValueError("sentinel timestamps must be on the hour")
    return pd.date_range(times.min(), times.max(), freq="h")


def _point_block(sub: pd.DataFrame, code: str, grid: pd.DatetimeIndex, cols: dict) -> pd.DataFrame:
    """Values at t and changes over k hours for one point, written into ``cols``."""
    sub = sub.reindex(grid)  # missing hours become NaN rows; no fill
    u, v = wind_uv(sub["wind_speed_10m"], sub["wind_direction_10m"])
    sub = sub.assign(wind_u=u, wind_v=v)
    for var in POINT_VALUE_VARS:
        cols[f"{PREFIX}_{code}_{var}"] = sub[var].to_numpy(dtype=float)
    for var in CHANGE_VARS:
        series = sub[var].astype(float)
        for k in CHANGE_HOURS:
            # Grid is complete, so shift(k) is exactly t−k hours.
            cols[f"{PREFIX}_{code}_{var}_chg_{k}h"] = (series - series.shift(k)).to_numpy()
    return sub


def add_control_point_features(df: pd.DataFrame, regional: pd.DataFrame, code: str) -> tuple[pd.DataFrame, list[str]]:
    """Same per-point columns for a control point (e.g. ERA5 at the Beijing centre). Not in the group."""
    reg = regional.copy()
    reg["event_time_local"] = to_local_naive(reg["event_time_local"])
    sub = reg[reg["point_code"] == code].set_index("event_time_local").sort_index()
    if sub.empty:
        raise KeyError(f"no rows for control point {code}")
    grid = _hourly_grid(sub.index.to_series())
    cols: dict[str, np.ndarray] = {}
    _point_block(sub, code, grid, cols)
    panel = pd.DataFrame(cols, index=grid)
    feats = panel.reindex(to_local_naive(df["event_time_local"]).to_numpy())
    feats.index = df.index
    return pd.concat([df, feats], axis=1), list(panel.columns)


def build_regional_panel(
    regional: pd.DataFrame,
    beijing: pd.DataFrame | None,
    *,
    rings: Sequence[str] = RINGS,
    north_wind_threshold_m_s: float = DEFAULT_NORTH_WIND_THRESHOLD_M_S,
) -> pd.DataFrame:
    """One row per local hour, columns = sentinel features at that hour (≤ t only)."""
    rings = tuple(rings)
    points = _points(rings)
    reg = regional.copy()
    reg["event_time_local"] = to_local_naive(reg["event_time_local"])
    if reg.duplicated(["point_code", "event_time_local"]).any():
        raise ValueError("duplicate point-hours in regional weather")
    grid = _hourly_grid(reg["event_time_local"])

    cols: dict[str, np.ndarray] = {}
    per_point: dict[str, pd.DataFrame] = {}
    for p in points:
        sub = reg[reg["point_code"] == p.code].set_index("event_time_local").sort_index()
        if sub.empty:
            raise KeyError(f"no rows for sentinel point {p.code}")
        per_point[p.code] = _point_block(sub, p.code, grid, cols)

    if beijing is not None:
        bj = beijing.copy()
        bj["event_time_local"] = to_local_naive(bj["event_time_local"])
        bj = bj.drop_duplicates("event_time_local").set_index("event_time_local").reindex(grid)
        bj_p = bj[BJ_PRESSURE].to_numpy(dtype=float)
        bj_t = bj[BJ_TEMPERATURE].to_numpy(dtype=float)
    else:
        bj_p = bj_t = np.full(len(grid), np.nan)

    for ring in rings:
        nw = per_point[NW_POINT_BY_RING[ring]]
        cols[f"{PREFIX}_{ring}_nw_pressure_minus_bj"] = nw["pressure_msl"].to_numpy(dtype=float) - bj_p
        cols[f"{PREFIX}_{ring}_nw_temperature_minus_bj"] = nw["temperature_2m"].to_numpy(dtype=float) - bj_t
        cols[f"{PREFIX}_{ring}_nw_north_wind_strong"] = north_wind_flag(
            nw["wind_speed_10m"], nw["wind_direction_10m"], north_wind_threshold_m_s
        )

    panel = pd.DataFrame(cols, index=grid)
    panel.index.name = "event_time_local"
    return panel[list(regional_feature_columns(rings))].reset_index()


def add_regional_features(
    df: pd.DataFrame,
    regional: pd.DataFrame,
    *,
    beijing: pd.DataFrame | None = None,
    rings: Sequence[str] = RINGS,
    north_wind_threshold_m_s: float = DEFAULT_NORTH_WIND_THRESHOLD_M_S,
) -> tuple[pd.DataFrame, FeatureGroup]:
    """Left-join sentinel features on ``event_time_local`` (local hour of origin t).

    Returns the frame with new columns and a ``FeatureGroup`` (name
    "Trạm gác ngoài Bắc Kinh", column list, rings) so a pipeline can switch the
    group on or off. Pass ``beijing`` (see ``load_beijing_reference``) for the
    north-west-minus-Beijing differences; without it those columns are NaN.
    Row order and count of ``df`` are preserved.
    """
    rings = tuple(rings)
    panel = build_regional_panel(
        regional, beijing, rings=rings, north_wind_threshold_m_s=north_wind_threshold_m_s
    )
    columns = tuple(c for c in panel.columns if c != "event_time_local")
    clash = [c for c in columns if c in df.columns]
    if clash:
        raise ValueError(f"columns already present: {clash[:5]}")
    key = to_local_naive(df["event_time_local"])
    feats = panel.set_index("event_time_local").reindex(key.to_numpy())
    feats.index = df.index
    out = pd.concat([df, feats], axis=1)
    return out, FeatureGroup(GROUP_NAME, columns, rings)
