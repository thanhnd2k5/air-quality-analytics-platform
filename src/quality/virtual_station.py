"""Virtual station: what this station would read, from the other stations.

Inputs for station s at hour t are PM2.5 of the OTHER eleven stations at t and
t-1, the weather recorded at s at t, hour of day and month. The PM2.5 of s
itself never enters its own design matrix, so a broken reading cannot pull its
own estimate along. Everything is at t or earlier (causal).

Four candidates, picked on validation by MAE on log1p (VIRTUAL_PICK_RULE):
  (a) ``idw3``    inverse-distance mean of the 3 nearest stations at t
  (b) ``median3`` median of the 3 nearest stations at t
  (c) ``histgb``  HistGradientBoostingRegressor on log1p, one per station
  (d) ``mlp``     MLPRegressor on log1p, one per station (optional, outside the course)
Learned candidates are fit on train only.

z = (log1p(obs) - log1p(virtual)) / scale, scale = 1.4826 * MAD of the
residual per station x season on train. For learned candidates the train
residuals are out-of-fold (leave-one-train-year-out), so the scale is not the
shrunken in-sample spread.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

from src.forecasting.spatial_calendar import _idw, _median_finite, nearest_neighbor_table
from src.quality.constants import (
    HISTGB_PARAMS,
    MAD_TO_SD,
    MLP_PARAMS,
    RANDOM_STATE,
    SCALE_FLOOR,
    VIRTUAL_METHODS,
)
from src.quality.panel import pm25_wide

WD_DEG = {
    "N": 0.0, "NNE": 22.5, "NE": 45.0, "ENE": 67.5, "E": 90.0, "ESE": 112.5, "SE": 135.0,
    "SSE": 157.5, "S": 180.0, "SSW": 202.5, "SW": 225.0, "WSW": 247.5, "W": 270.0,
    "WNW": 292.5, "NW": 315.0, "NNW": 337.5,
}
WEATHER_INPUTS = ("temp", "pres", "dewp", "rain", "wspm", "wd_sin", "wd_cos")
SEASON_OF_MONTH = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
                   6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}


@dataclass
class PanelArrays:
    """Complete hourly grid: times x stations, plus per-station weather."""

    times: pd.DatetimeIndex
    station_keys: list[int]
    station_names: list[str]
    pm: np.ndarray  # (T, S) raw PM2.5
    weather: np.ndarray  # (T, S, W)

    @property
    def log_pm(self) -> np.ndarray:
        with np.errstate(invalid="ignore"):
            return np.log1p(np.clip(self.pm, 0.0, None))


def panel_arrays(panel: pd.DataFrame, *, value_col: str = "pm25") -> PanelArrays:
    """Pivot the long hourly panel (load_hourly_panel shape) to arrays."""
    wide = pm25_wide(panel, value_col=value_col)
    keys = [int(k) for k in wide.columns]
    names_map = panel.drop_duplicates("station_key").set_index("station_key")["station_name"].to_dict()
    frame = panel.copy()
    frame["event_time_local"] = pd.to_datetime(frame["event_time_local"])
    deg = frame["wd"].astype("string").map(WD_DEG).astype(float) if "wd" in frame.columns else np.nan
    frame["wd_sin"] = np.sin(np.radians(deg))
    frame["wd_cos"] = np.cos(np.radians(deg))
    weather = np.full((len(wide), len(keys), len(WEATHER_INPUTS)), np.nan)
    for j, key in enumerate(keys):
        sub = frame[frame["station_key"] == key].set_index("event_time_local")
        for w, col in enumerate(WEATHER_INPUTS):
            if col in sub.columns:
                weather[:, j, w] = sub[col].reindex(wide.index).to_numpy(dtype=float)
    return PanelArrays(
        times=wide.index,
        station_keys=keys,
        station_names=[str(names_map[k]) for k in keys],
        pm=wide.to_numpy(dtype=float),
        weather=weather,
    )


def neighbor_index(arrays: PanelArrays, stations: pd.DataFrame, n_neighbors: int = 3) -> dict[int, tuple[list[int], np.ndarray]]:
    """Column indices and IDW weights of the n nearest OTHER stations, per station column."""
    table = nearest_neighbor_table(stations[stations["station_name"].isin(arrays.station_names)], n_neighbors=n_neighbors)
    pos = {name: j for j, name in enumerate(arrays.station_names)}
    out: dict[int, tuple[list[int], np.ndarray]] = {}
    for j, name in enumerate(arrays.station_names):
        sub = table[table["station_name"] == name].sort_values("neighbor_rank")
        cols = [pos[n] for n in sub["neighbor_name"]]
        if j in cols:
            raise ValueError("a station cannot be its own neighbour")
        out[j] = (cols, sub["weight"].to_numpy(dtype=float))
    return out


def design_matrix(arrays: PanelArrays, j: int, rows: np.ndarray | slice | None = None) -> np.ndarray:
    """Features for station column j. Column j of PM2.5 is never read.

    Columns: log1p PM2.5 of the 11 other stations at t, the same at t-1,
    median of the others at t (log1p), weather of station j at t, hour, month.
    """
    log_pm = arrays.log_pm
    others = [c for c in range(log_pm.shape[1]) if c != j]
    cur = log_pm[:, others]
    prev = np.vstack([np.full((1, len(others)), np.nan), cur[:-1]])
    with np.errstate(all="ignore"):
        med, _ = _median_finite(cur)
    hours = arrays.times.hour.to_numpy(dtype=float)[:, None]
    months = arrays.times.month.to_numpy(dtype=float)[:, None]
    x = np.hstack([cur, prev, med[:, None], arrays.weather[:, j, :], hours, months])
    if rows is not None:
        x = x[rows]
    return x


def design_columns(arrays: PanelArrays, j: int) -> list[str]:
    others = [arrays.station_names[c] for c in range(len(arrays.station_names)) if c != j]
    return (
        [f"log_pm_{n}_t" for n in others]
        + [f"log_pm_{n}_tm1" for n in others]
        + ["log_pm_others_median_t"]
        + list(WEATHER_INPUTS)
        + ["hour", "month"]
    )


class _MLPWrapper:
    """Impute (train medians + missing flags), scale, then MLP. Fit on train rows only."""

    def __init__(self, params: dict[str, Any]):
        self.params = params

    def fit(self, x: np.ndarray, y: np.ndarray) -> "_MLPWrapper":
        self.fill_ = np.nanmedian(x, axis=0)
        self.fill_ = np.where(np.isfinite(self.fill_), self.fill_, 0.0)
        z = self._prep(x, fit=True)
        self.model_ = MLPRegressor(**self.params).fit(z, y)
        return self

    def _prep(self, x: np.ndarray, *, fit: bool = False) -> np.ndarray:
        miss = ~np.isfinite(x)
        filled = np.where(miss, self.fill_[None, :], x)
        # hour and month (last two columns) as cycles
        hour = filled[:, -2]
        month = filled[:, -1]
        cyc = np.column_stack([
            np.sin(2 * np.pi * hour / 24), np.cos(2 * np.pi * hour / 24),
            np.sin(2 * np.pi * month / 12), np.cos(2 * np.pi * month / 12),
        ])
        body = np.hstack([filled[:, :-2], miss[:, :-2].astype(float), cyc])
        if fit:
            self.scaler_ = StandardScaler().fit(body)
        return self.scaler_.transform(body)

    def predict(self, x: np.ndarray) -> np.ndarray:
        return self.model_.predict(self._prep(x))


def _new_model(method: str):
    if method == "histgb":
        return HistGradientBoostingRegressor(**HISTGB_PARAMS)
    if method == "mlp":
        return _MLPWrapper(MLP_PARAMS)
    raise ValueError(f"not a learned method: {method}")


@dataclass
class VirtualStation:
    method: str
    station_keys: list[int]
    station_names: list[str]
    neighbors: dict[int, tuple[list[int], np.ndarray]]
    models: dict[int, Any] = field(default_factory=dict)
    scale: dict[tuple[int, str], float] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def predict(self, arrays: PanelArrays, rows: np.ndarray | None = None) -> np.ndarray:
        """Virtual PM2.5 (µg/m³), shape (T, S) or (len(rows), S)."""
        if [int(k) for k in arrays.station_keys] != list(self.station_keys):
            raise ValueError("station order differs from the fitted virtual station")
        return predict_method(self.method, arrays, self.neighbors, self.models, rows=rows)

    def scale_array(self, arrays: PanelArrays, rows: np.ndarray | None = None) -> np.ndarray:
        times = arrays.times if rows is None else arrays.times[rows]
        seasons = np.array([SEASON_OF_MONTH[m] for m in times.month])
        out = np.full((len(times), len(self.station_keys)), np.nan)
        for j in range(len(self.station_keys)):
            for season in ("winter", "spring", "summer", "autumn"):
                out[seasons == season, j] = self.scale.get((j, season), np.nan)
        return out


def predict_method(
    method: str,
    arrays: PanelArrays,
    neighbors: dict[int, tuple[list[int], np.ndarray]],
    models: dict[int, Any] | None = None,
    *,
    rows: np.ndarray | None = None,
) -> np.ndarray:
    n_rows = len(arrays.times) if rows is None else len(rows)
    out = np.full((n_rows, len(arrays.station_keys)), np.nan)
    pm = arrays.pm if rows is None else arrays.pm[rows]
    for j in range(len(arrays.station_keys)):
        cols, weights = neighbors[j]
        if method == "idw3":
            out[:, j] = _idw(pm[:, cols], weights)
        elif method == "median3":
            with np.errstate(all="ignore"):
                out[:, j] = _median_finite(pm[:, cols])[0]
        else:
            x = design_matrix(arrays, j, rows)
            out[:, j] = np.expm1(models[j].predict(x))
    return np.clip(out, 0.0, None)


def fit_learned(
    method: str,
    arrays: PanelArrays,
    train_rows: np.ndarray,
    *,
    station_cols: Sequence[int] | None = None,
) -> dict[int, Any]:
    """One model per station on train rows with observed PM2.5."""
    models: dict[int, Any] = {}
    y_all = arrays.log_pm
    for j in station_cols if station_cols is not None else range(len(arrays.station_keys)):
        x = design_matrix(arrays, j)
        sel = train_rows & np.isfinite(y_all[:, j])
        models[j] = _new_model(method).fit(x[sel], y_all[sel, j])
    return models


def residual_log(obs: np.ndarray, virtual: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.log1p(np.clip(obs, 0.0, None)) - np.log1p(np.clip(virtual, 0.0, None))


def mad_scale(resid: np.ndarray, times: pd.DatetimeIndex, mask: np.ndarray) -> dict[tuple[int, str], float]:
    """1.4826 * MAD of residual per station column x season on rows in ``mask``."""
    seasons = np.array([SEASON_OF_MONTH[m] for m in times.month])
    out: dict[tuple[int, str], float] = {}
    for j in range(resid.shape[1]):
        for season in ("winter", "spring", "summer", "autumn"):
            r = resid[mask & (seasons == season), j]
            r = r[np.isfinite(r)]
            if len(r) == 0:
                out[(j, season)] = float("nan")
                continue
            mad = float(np.median(np.abs(r - np.median(r))))
            out[(j, season)] = max(MAD_TO_SD * mad, SCALE_FLOOR)
    return out


def oof_virtual(method: str, arrays: PanelArrays, train_rows: np.ndarray) -> np.ndarray:
    """Out-of-fold virtual on train: leave one train year out."""
    out = np.full(arrays.pm.shape, np.nan)
    years = arrays.times.year.to_numpy()
    for year in sorted(set(years[train_rows])):
        hold = train_rows & (years == year)
        fit_rows = train_rows & (years != year)
        models = fit_learned(method, arrays, fit_rows)
        idx = np.flatnonzero(hold)
        neigh = {j: ([], np.array([])) for j in range(len(arrays.station_keys))}
        out[idx] = predict_method(method, arrays, neigh, models, rows=idx)
    return out


def compare_methods(
    arrays: PanelArrays,
    neighbors: dict[int, tuple[list[int], np.ndarray]],
    train_rows: np.ndarray,
    val_rows: np.ndarray,
    methods: Sequence[str] = VIRTUAL_METHODS,
) -> tuple[pd.DataFrame, dict[str, dict[int, Any]], dict[str, np.ndarray]]:
    """Val MAE on log1p for each candidate (pooled and per station)."""
    rows = []
    fitted: dict[str, dict[int, Any]] = {}
    preds: dict[str, np.ndarray] = {}
    y = arrays.log_pm
    for method in methods:
        models = fit_learned(method, arrays, train_rows) if method in ("histgb", "mlp") else {}
        fitted[method] = models
        pred = predict_method(method, arrays, neighbors, models)
        preds[method] = pred
        resid = np.abs(y - np.log1p(pred))
        for split, sel in (("train", train_rows), ("val", val_rows)):
            ok = sel[:, None] & np.isfinite(resid)
            rows.append(
                {
                    "method": method,
                    "split": split,
                    "station_key": "all",
                    "n": int(ok.sum()),
                    "mae_log1p": float(resid[ok].mean()),
                    "mae_ug_m3": float(np.abs(arrays.pm - pred)[ok].mean()),
                }
            )
            if split == "val":
                for j, key in enumerate(arrays.station_keys):
                    okj = sel & np.isfinite(resid[:, j])
                    rows.append(
                        {
                            "method": method,
                            "split": split,
                            "station_key": str(key),
                            "n": int(okj.sum()),
                            "mae_log1p": float(resid[okj, j].mean()),
                            "mae_ug_m3": float(np.abs(arrays.pm[okj, j] - pred[okj, j]).mean()),
                        }
                    )
    return pd.DataFrame(rows), fitted, preds


def pick_method(table: pd.DataFrame) -> str:
    """VIRTUAL_PICK_RULE: lowest pooled val MAE on log1p; ties go to the simpler method."""
    pooled = table[(table["split"] == "val") & (table["station_key"] == "all")].copy()
    order = {m: i for i, m in enumerate(VIRTUAL_METHODS)}
    pooled["order"] = pooled["method"].map(order)
    pooled = pooled.sort_values(["mae_log1p", "order"])
    return str(pooled.iloc[0]["method"])


def z_scores(
    vs: VirtualStation,
    arrays: PanelArrays,
    *,
    virtual: np.ndarray | None = None,
    rows: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(virtual, resid, z), each (T, S) or (len(rows), S)."""
    if virtual is None:
        virtual = vs.predict(arrays, rows=rows)
    obs = arrays.pm if rows is None else arrays.pm[rows]
    resid = residual_log(obs, virtual)
    z = resid / vs.scale_array(arrays, rows=rows)
    return virtual, resid, z
