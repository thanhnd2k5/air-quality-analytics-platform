"""Hourly station panel from the UCI files, and PM2.5 feature recomputation.

``load_hourly_panel`` returns every station-hour of the UCI release
(2013-03-01 00:00 .. 2017-02-28 23:00, 12 stations, 420,768 rows). The DWH
fact has the same grid (one row per station-hour), so clock lags on this panel
are the lags ``src/forecasting/features.py`` built.

``recompute_pm25_features`` rebuilds every PM2.5-derived column of
FEATURE_COLS_V2 for a set of matrix rows from any hourly PM2.5 panel (clean,
corrupted or substituted). It reproduces the semantics of features.py:
clock lags on a complete hourly grid, rolling means that include t with
``min_periods = max(1, w // 2)``, delta = PM2.5(t) - lag_1, and the causal
dirty-hour streak (a null breaks the streak).
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from src.forecasting.constants import (
    EPISODE_MIN_HOURS,
    EPISODE_THRESHOLD,
    ML_START,
    PM25_LAGS,
    PM25_ROLL_WINDOWS,
)
from src.forecasting.features import _causal_dirty_streak
from src.quality.constants import (
    HOURLY_PANEL_CACHE,
    PANEL_END,
    PANEL_START,
    ROOT,
    STATION_MAP,
    UCI_DIR,
)

UCI_RENAME = {
    "PM2.5": "pm25",
    "PM10": "pm10",
    "SO2": "so2",
    "NO2": "no2",
    "CO": "co",
    "O3": "o3",
    "TEMP": "temp",
    "PRES": "pres",
    "DEWP": "dewp",
    "RAIN": "rain",
    "wd": "wd",
    "WSPM": "wspm",
    "station": "station_name",
}
PANEL_COLUMNS = (
    "station_key",
    "station_name",
    "event_time_local",
    "pm25",
    "pm10",
    "so2",
    "no2",
    "co",
    "o3",
    "temp",
    "pres",
    "dewp",
    "rain",
    "wd",
    "wspm",
)

PM25_FEATURE_COLS: tuple[str, ...] = (
    "pm25_ug_m3",
    *(f"pm25_lag_{k}" for k in PM25_LAGS),
    *(f"pm25_roll_mean_{w}" for w in PM25_ROLL_WINDOWS),
    "pm25_delta_1",
    "hours_into_episode",
    "in_episode_flag",
)


def station_keys() -> pd.DataFrame:
    keys = pd.read_csv(STATION_MAP)[["station_key", "station_name"]].copy()
    keys["station_key"] = keys["station_key"].astype(int)
    return keys


def _read_uci(uci_dir: Path) -> pd.DataFrame:
    files = sorted(uci_dir.glob("PRSA_Data_*_20130301-20170228.csv"))
    if len(files) != 12:
        raise FileNotFoundError(f"expected 12 UCI station files in {uci_dir}, found {len(files)}")
    frames = []
    for path in files:
        raw = pd.read_csv(path)
        raw["event_time_local"] = pd.to_datetime(raw[["year", "month", "day", "hour"]])
        frames.append(raw.rename(columns=UCI_RENAME))
    return pd.concat(frames, ignore_index=True)


def load_hourly_panel(*, use_cache: bool = True, uci_dir: Path | None = None) -> pd.DataFrame:
    """All station-hours 2013-03-01 00:00 .. 2017-02-28 23:00 from the UCI files.

    Columns: station_key, station_name, event_time_local, pm25, pm10, so2, no2,
    co, o3, temp, pres, dewp, rain, wd, wspm. Values are copied as published;
    nothing is filled.
    """
    if use_cache and uci_dir is None and HOURLY_PANEL_CACHE.is_file():
        panel = pd.read_parquet(HOURLY_PANEL_CACHE)
        panel["event_time_local"] = pd.to_datetime(panel["event_time_local"])
        return panel
    raw = _read_uci(uci_dir or UCI_DIR)
    panel = raw.merge(station_keys(), on="station_name", how="left")
    if panel["station_key"].isna().any():
        raise KeyError("UCI station without a station_key in station_cluster_assignment.csv")
    panel["station_key"] = panel["station_key"].astype(int)
    panel = panel.loc[:, list(PANEL_COLUMNS)]
    for col in PANEL_COLUMNS[3:]:
        if col != "wd":
            panel[col] = pd.to_numeric(panel[col], errors="coerce").astype(float)
    panel["wd"] = panel["wd"].astype("string")
    panel = panel.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    if panel.duplicated(["station_key", "event_time_local"]).any():
        raise ValueError("duplicate station-hour in UCI panel")
    expected = pd.date_range(PANEL_START, PANEL_END, freq="h")
    counts = panel.groupby("station_key").size()
    if (counts != len(expected)).any():
        raise ValueError("UCI panel is not a complete hourly grid")
    if use_cache and uci_dir is None:
        HOURLY_PANEL_CACHE.parent.mkdir(parents=True, exist_ok=True)
        panel.to_parquet(HOURLY_PANEL_CACHE, index=False)
    return panel


def pm25_wide(
    pm25_panel: pd.DataFrame,
    *,
    value_col: str = "pm25",
    start: str | pd.Timestamp | None = None,
    end: str | pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Time × station_key matrix on a complete hourly grid."""
    frame = pm25_panel.loc[:, ["station_key", "event_time_local", value_col]].copy()
    frame["event_time_local"] = pd.to_datetime(frame["event_time_local"])
    wide = frame.pivot(index="event_time_local", columns="station_key", values=value_col).sort_index()
    lo = pd.Timestamp(start) if start is not None else wide.index.min()
    hi = pd.Timestamp(end) if end is not None else wide.index.max()
    return wide.reindex(pd.date_range(lo, hi, freq="h")).astype(float)


def _resolve_value_col(pm25_panel: pd.DataFrame, value_col: str | None) -> str:
    if value_col is not None:
        return value_col
    for name in ("pm25_used", "pm25", "pm25_ug_m3"):
        if name in pm25_panel.columns:
            return name
    raise KeyError("pm25_panel needs a pm25_used, pm25 or pm25_ug_m3 column")


def pm25_feature_panel(
    pm25_panel: pd.DataFrame,
    *,
    value_col: str | None = None,
    grid_start: str = ML_START,
) -> pd.DataFrame:
    """PM2.5 features for every station-hour of the panel (long format).

    The grid starts at ``grid_start`` (the DWH extract started at ML_START), so
    rolling sums are accumulated over the same hours as the stored matrix.
    """
    col = _resolve_value_col(pm25_panel, value_col)
    wide = pm25_wide(pm25_panel, value_col=col)
    wide = wide.loc[wide.index >= pd.Timestamp(grid_start)]
    pieces = []
    for station in wide.columns:
        s = wide[station]
        part = pd.DataFrame({"pm25_ug_m3": s.to_numpy()}, index=wide.index)
        for k in PM25_LAGS:
            part[f"pm25_lag_{k}"] = s.shift(k).to_numpy()
        for w in PM25_ROLL_WINDOWS:
            part[f"pm25_roll_mean_{w}"] = s.rolling(window=w, min_periods=max(1, w // 2)).mean().to_numpy()
        part["pm25_delta_1"] = part["pm25_ug_m3"] - part["pm25_lag_1"]
        streak = _causal_dirty_streak(s.to_numpy(dtype=float), threshold=EPISODE_THRESHOLD)
        part["hours_into_episode"] = streak.astype(np.int32)
        part["in_episode_flag"] = (streak >= EPISODE_MIN_HOURS).astype(np.int8)
        part["station_key"] = int(station)
        part.index.name = "event_time_local"
        pieces.append(part.reset_index())
    return pd.concat(pieces, ignore_index=True)


def recompute_pm25_features(
    matrix_rows: pd.DataFrame,
    pm25_panel: pd.DataFrame,
    *,
    value_col: str | None = None,
    grid_start: str = ML_START,
) -> pd.DataFrame:
    """Copy of ``matrix_rows`` with every PM2.5-derived feature rebuilt from the panel.

    ``pm25_panel`` is an hourly (station_key, event_time_local, value) frame.
    The value column is ``value_col`` when given, else ``pm25_used`` if present
    (a substituted panel), else ``pm25``. Rows keep their order and every
    non-PM2.5 column (labels included) is left as it was.
    """
    feats = pm25_feature_panel(pm25_panel, value_col=value_col, grid_start=grid_start)
    out = matrix_rows.copy()
    keys = pd.MultiIndex.from_arrays(
        [out["station_key"].astype(int).to_numpy(), pd.to_datetime(out["event_time_local"]).to_numpy()]
    )
    indexed = feats.set_index(["station_key", "event_time_local"])
    pos = indexed.index.get_indexer(keys)
    if (pos < 0).any():
        raise KeyError(f"{int((pos < 0).sum())} matrix rows have no hour in the PM2.5 panel")
    for col in PM25_FEATURE_COLS:
        values = indexed[col].to_numpy()[pos]
        if col in out.columns:
            values = values.astype(out[col].dtype, copy=False) if col in (
                "hours_into_episode",
                "in_episode_flag",
            ) else values
        out[col] = values
    return out


def compare_pm25_features(
    recomputed: pd.DataFrame,
    stored: pd.DataFrame,
    *,
    cols: Iterable[str] = PM25_FEATURE_COLS,
    atol: float = 1e-9,
) -> pd.DataFrame:
    """Per-column mismatch counts (exact and beyond ``atol``) between two aligned frames."""
    rows = []
    for col in cols:
        a = pd.to_numeric(recomputed[col], errors="coerce").to_numpy(dtype=float)
        b = pd.to_numeric(stored[col], errors="coerce").to_numpy(dtype=float)
        both_nan = np.isnan(a) & np.isnan(b)
        exact = (a == b) | both_nan
        close = np.isclose(a, b, rtol=0.0, atol=atol) | both_nan
        rows.append(
            {
                "column": col,
                "rows": int(len(a)),
                "mismatch_exact": int((~exact).sum()),
                "mismatch_beyond_atol": int((~close).sum()),
                "max_abs_diff": float(np.nanmax(np.abs(a - b))) if len(a) else 0.0,
            }
        )
    return pd.DataFrame(rows)


def substitute_flagged(
    pm25_panel: pd.DataFrame,
    flags: pd.DataFrame,
    virtual: pd.DataFrame,
    *,
    value_col: str = "pm25",
    mode: str = "causal",
) -> pd.DataFrame:
    """Add ``pm25_used`` (virtual where a causal alarm fires, observed otherwise).

    ``flags`` holds one row per flagged station-hour (station_key,
    event_time_local, mode, is_alarm or detector). Soft-only reasons
    (``is_alarm`` False) never substitute. ``virtual`` holds station_key,
    event_time_local, virtual_pm25. ``pm25_observed`` keeps the original value.
    The input frame is not modified.
    """
    out = pm25_panel.copy()
    out["event_time_local"] = pd.to_datetime(out["event_time_local"])
    out["pm25_observed"] = out[value_col].astype(float)
    sel = flags
    if "mode" in sel.columns:
        sel = sel[sel["mode"] == mode]
    if "is_alarm" in sel.columns:
        sel = sel[sel["is_alarm"].astype(bool)]
    alarm_keys = pd.MultiIndex.from_frame(
        sel.loc[:, ["station_key", "event_time_local"]]
        .assign(event_time_local=lambda d: pd.to_datetime(d["event_time_local"]))
        .drop_duplicates()
    )
    keys = pd.MultiIndex.from_arrays([out["station_key"].astype(int), out["event_time_local"]])
    flagged = keys.isin(alarm_keys)
    vt = virtual.loc[:, ["station_key", "event_time_local", "virtual_pm25"]].copy()
    vt["event_time_local"] = pd.to_datetime(vt["event_time_local"])
    vt = vt.drop_duplicates(["station_key", "event_time_local"]).set_index(["station_key", "event_time_local"])
    vpos = vt.index.get_indexer(keys)
    vvals = np.full(len(out), np.nan)
    ok = vpos >= 0
    vvals[ok] = vt["virtual_pm25"].to_numpy(dtype=float)[vpos[ok]]
    use_virtual = flagged & np.isfinite(vvals)
    out["pm25_used"] = np.where(use_virtual, vvals, out["pm25_observed"].to_numpy())
    out["pm25_substituted"] = use_virtual
    return out


__all__ = [
    "PM25_FEATURE_COLS",
    "compare_pm25_features",
    "load_hourly_panel",
    "pm25_feature_panel",
    "pm25_wide",
    "recompute_pm25_features",
    "station_keys",
    "substitute_flagged",
]

_ = ROOT  # re-exported path root for scripts
