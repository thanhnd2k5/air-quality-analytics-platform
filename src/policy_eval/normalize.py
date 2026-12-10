"""Core Weather Normalization engine: 14-day Block CV, Ablation, Monte Carlo Resampling, Theil-Sen."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import theilslopes
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error

from src.policy_eval.constants import (
    CAT_COLS,
    FEATURES_M0,
    FEATURES_M1,
    FEATURES_M2,
    MET_COLS_M2,
    N_FOLDS,
    N_RESAMPLE_CI,
    N_RESAMPLE_FULL,
    N_RESAMPLE_SEASONAL,
    POLLUTANT_LABELS,
    RANDOM_STATE,
    SEASONAL_HALF_WINDOW,
    TIME_STATION_COLS,
    assert_no_leakage,
)


@dataclass
class PollutantRunResult:
    pollutant_col: str
    pollutant: str
    cv_ablation: dict[str, Any]
    full_model: HistGradientBoostingRegressor
    fold_models: list[HistGradientBoostingRegressor]
    hourly_norm: pd.DataFrame
    theil_sen_annual: dict[str, float]


def make_histgb(feature_cols: tuple[str, ...]) -> HistGradientBoostingRegressor:
    assert_no_leakage(feature_cols)
    cat_idx = [list(feature_cols).index(c) for c in CAT_COLS if c in feature_cols]
    return HistGradientBoostingRegressor(
        loss="squared_error",
        max_iter=180,
        max_depth=8,
        learning_rate=0.08,
        min_samples_leaf=50,
        l2_regularization=1.0,
        categorical_features=cat_idx if cat_idx else None,
        random_state=RANDOM_STATE,
    )


def evaluate_block_cv(
    df: pd.DataFrame,
    target_col: str,
    feature_cols: tuple[str, ...],
) -> tuple[dict[str, float], list[HistGradientBoostingRegressor]]:
    """5-fold 14-day contiguous block-grouped cross-validation (shared across 12 stations)."""
    assert_no_leakage(feature_cols)
    sub = df[df[target_col].notna()].reset_index(drop=True)
    X = sub[list(feature_cols)].to_numpy(dtype=np.float32)
    y = sub[target_col].to_numpy(dtype=float)
    folds = sub["cv_fold"].to_numpy(dtype=int)

    oof = np.empty(len(sub), dtype=float)
    models: list[HistGradientBoostingRegressor] = []
    for k in range(N_FOLDS):
        tr = folds != k
        va = folds == k
        mdl = make_histgb(feature_cols)
        mdl.fit(X[tr], y[tr])
        oof[va] = np.clip(mdl.predict(X[va]), 0.0, None)
        models.append(mdl)

    return (
        {
            "n_rows": int(len(sub)),
            "oof_r2": float(r2_score(y, oof)),
            "oof_rmse": float(root_mean_squared_error(y, oof)),
            "oof_mae": float(mean_absolute_error(y, oof)),
            "oof_bias": float(np.mean(oof - y)),
            "obs_mean": float(np.mean(y)),
        },
        models,
    )


def build_weather_pools(
    df: pd.DataFrame,
) -> tuple[
    np.ndarray,
    np.ndarray,
    dict[tuple[int, int, int], np.ndarray],
    dict[int, np.ndarray],
]:
    """Pre-compute deterministic weather resampling pools for Seasonal (+/-14d) & Full-Year modes.

    - Seasonal (+/-14d): holds (date_unix, day_of_year, weekday, hour, station_key) fixed and
      resamples only meteorology from the same (station_key, hour, doy +/- 14d).
    - Full-Year (Grange 2018 / Vu 2019 deseasonalized + deweathered): holds ONLY (date_unix,
      station_key) fixed and resamples intact historical rows (calendar + meteorology together)
      stratified equally across all 12 months (20 draws/month = 240 draws/station-day) so no
      out-of-distribution summer-day + winter-weather pairs can ever occur.
    """
    met_mat = df[list(MET_COLS_M2)].to_numpy(dtype=np.float32)
    full_X_mat = df[list(FEATURES_M2)].to_numpy(dtype=np.float32)
    st_arr = df["station_key"].to_numpy(dtype=int)
    hr_arr = df["hour"].to_numpy(dtype=int)
    doy_arr = df["day_of_year"].to_numpy(dtype=int)
    mo_arr = df["month"].to_numpy(dtype=int)
    unique_doys = np.unique(doy_arr)

    rng_s = np.random.default_rng(RANDOM_STATE)
    rng_f = np.random.default_rng(RANDOM_STATE + 101)
    seasonal_map: dict[tuple[int, int, int], np.ndarray] = {}
    full_station_pool: dict[int, np.ndarray] = {}
    per_month = max(1, N_RESAMPLE_FULL // 12)

    for st in range(1, 13):
        st_mask = st_arr == st
        month_draws: list[np.ndarray] = []
        for mo in range(1, 13):
            cand_m = np.where(st_mask & (mo_arr == mo))[0]
            month_draws.append(
                rng_f.choice(cand_m, size=per_month, replace=len(cand_m) < per_month).astype(np.int32)
            )
        full_station_pool[st] = np.concatenate(month_draws)

        for hr in range(24):
            pool_idx = np.where(st_mask & (hr_arr == hr))[0]
            pool_doy = doy_arr[pool_idx]
            for d in unique_doys:
                diff = np.abs(pool_doy - int(d))
                circ = np.minimum(diff, 365 - diff)
                cand = pool_idx[circ <= SEASONAL_HALF_WINDOW]
                seasonal_map[(st, hr, int(d))] = rng_s.choice(
                    cand,
                    size=N_RESAMPLE_SEASONAL,
                    replace=len(cand) < N_RESAMPLE_SEASONAL,
                ).astype(np.int32)

    return met_mat, full_X_mat, seasonal_map, full_station_pool


def compute_full_year_normalized(
    model: HistGradientBoostingRegressor,
    sub: pd.DataFrame,
    full_X_mat: np.ndarray,
    full_station_pool: dict[int, np.ndarray],
) -> np.ndarray:
    """Exact Grange (2018) / Vu (2019) full-year deweathered & deseasonalized trend.

    Holds ONLY (station_key, date_unix) fixed and averages predictions across N_RESAMPLE_FULL
    month-stratified historical (calendar + meteorology) rows of the same station.
    """
    uniq = sub[["station_key", "date_unix"]].drop_duplicates().reset_index(drop=True)
    lookup: dict[tuple[int, int], float] = {}
    for st, grp in uniq.groupby("station_key", sort=False):
        days = grp["date_unix"].to_numpy(dtype=np.float32)
        pool_rows = full_X_mat[full_station_pool[int(st)]]  # shape: (D, n_feat)
        n_draws = len(pool_rows)
        n_days = len(days)
        # Repeat pool for each day and overwrite only column 0 (date_unix)
        Xb = np.tile(pool_rows, (n_days, 1))
        Xb[:, 0] = np.repeat(days, n_draws)
        preds = np.clip(model.predict(Xb), 0.0, None).reshape(n_days, n_draws).mean(axis=1)
        for d_val, p_val in zip(grp["date_unix"].to_numpy(dtype=int), preds):
            lookup[(int(st), int(d_val))] = float(p_val)

    st_s = sub["station_key"].to_numpy(dtype=int)
    du_s = sub["date_unix"].to_numpy(dtype=int)
    return np.fromiter((lookup[(int(s), int(d))] for s, d in zip(st_s, du_s)), dtype=float, count=len(sub))


def _batched_resample_predict(
    model: HistGradientBoostingRegressor,
    t_mat: np.ndarray,
    met_mat: np.ndarray,
    pool_indices: np.ndarray,
    *,
    n_draws: int,
    batch_draws: int = 8,
) -> np.ndarray:
    n_rows = len(t_mat)
    n_t = t_mat.shape[1]
    n_feat = n_t + met_mat.shape[1]
    acc = np.zeros(n_rows, dtype=np.float64)
    for s in range(0, n_draws, batch_draws):
        e = min(s + batch_draws, n_draws)
        k = e - s
        Xb = np.empty((n_rows * k, n_feat), dtype=np.float32)
        Xb[:, :n_t] = np.tile(t_mat, (k, 1))
        for j, dcol in enumerate(range(s, e)):
            Xb[j * n_rows : (j + 1) * n_rows, n_t:] = met_mat[pool_indices[:, dcol]]
        preds = np.clip(model.predict(Xb), 0.0, None).reshape(k, n_rows)
        acc += preds.sum(axis=0)
    return acc / float(n_draws)


def compute_theil_sen_slope(monthly_df: pd.DataFrame, value_col: str) -> dict[str, float]:
    """Theil-Sen robust annual slope (ug/m3 per year) + 95% CI on monthly normalized trend."""
    m = monthly_df.sort_values(["year", "month"]).reset_index(drop=True)
    x_years = (m["year"].to_numpy(dtype=float) - 2013.0) + (m["month"].to_numpy(dtype=float) - 0.5) / 12.0
    y_vals = m[value_col].to_numpy(dtype=float)
    res = theilslopes(y_vals, x_years, alpha=0.95)
    return {
        "slope_per_year": float(res.slope),
        "ci95_low_per_year": float(res.low_slope),
        "ci95_high_per_year": float(res.high_slope),
        "intercept_2013": float(res.intercept),
    }


def aggregate_with_fold_ci(df_norm: pd.DataFrame, group_cols: list[str]) -> pd.DataFrame:
    """Aggregate observed, seasonal & full normalized means + 95% CI across 5 OOF fold models."""
    fold_cols = [f"fold_{k}" for k in range(N_FOLDS)]
    agg_cols = ["observed", "norm_seasonal", "norm_full", "met_anomaly", *fold_cols]
    g = df_norm.groupby(group_cols, as_index=False).agg(
        n_hours=("observed", "count"),
        **{c: (c, "mean") for c in agg_cols},
    )
    fmat = g[fold_cols].to_numpy(dtype=float)
    std_f = fmat.std(axis=1, ddof=1)
    half_ci = 2.7764 * std_f / math.sqrt(N_FOLDS)
    g["norm_ci95_low"] = np.clip(g["norm_seasonal"] - half_ci, 0.0, None)
    g["norm_ci95_high"] = g["norm_seasonal"] + half_ci
    g["met_ci95_low"] = g["observed"] - g["norm_ci95_high"]
    g["met_ci95_high"] = g["observed"] - g["norm_ci95_low"]
    return g.drop(columns=fold_cols)


def run_pollutant_normalization(
    base: pd.DataFrame,
    target_col: str,
    met_mat: np.ndarray,
    full_X_mat: np.ndarray,
    seasonal_map: dict[tuple[int, int, int], np.ndarray],
    full_station_pool: dict[int, np.ndarray],
) -> PollutantRunResult:
    """Run 3-tier ablation CV (M0/M1/M2) + full model + Seasonal & Full-Year resampling + CI."""
    label = POLLUTANT_LABELS[target_col]
    m0_cv, _ = evaluate_block_cv(base, target_col, FEATURES_M0)
    m1_cv, _ = evaluate_block_cv(base, target_col, FEATURES_M1)
    m2_cv, fold_models = evaluate_block_cv(base, target_col, FEATURES_M2)

    cv_ablation = {
        "m0_surface_weather": m0_cv,
        "m1_plus_openmeteo_pbl_24h": m1_cv,
        "m2_plus_hysplit_cluster": m2_cv,
        "delta_r2_m1_vs_m0": float(m1_cv["oof_r2"] - m0_cv["oof_r2"]),
        "delta_r2_m2_vs_m1": float(m2_cv["oof_r2"] - m1_cv["oof_r2"]),
        "delta_r2_m2_vs_m0": float(m2_cv["oof_r2"] - m0_cv["oof_r2"]),
        "delta_mae_m2_vs_m0": float(m2_cv["oof_mae"] - m0_cv["oof_mae"]),
    }

    sub = base[base[target_col].notna()].reset_index(drop=True)
    full_model = make_histgb(FEATURES_M2)
    full_model.fit(sub[list(FEATURES_M2)].to_numpy(dtype=np.float32), sub[target_col].to_numpy(dtype=float))

    n_rows = len(sub)
    t_mat = sub[list(TIME_STATION_COLS)].to_numpy(dtype=np.float32)
    st_arr = sub["station_key"].to_numpy(dtype=int)
    hr_arr = sub["hour"].to_numpy(dtype=int)
    doy_arr = sub["day_of_year"].to_numpy(dtype=int)

    seasonal_idx = np.empty((n_rows, N_RESAMPLE_SEASONAL), dtype=np.int32)
    for i in range(n_rows):
        seasonal_idx[i] = seasonal_map[(st_arr[i], hr_arr[i], doy_arr[i])]

    norm_seasonal = _batched_resample_predict(
        full_model, t_mat, met_mat, seasonal_idx, n_draws=N_RESAMPLE_SEASONAL, batch_draws=10
    )
    norm_full = compute_full_year_normalized(full_model, sub, full_X_mat, full_station_pool)

    # 5-fold ensemble CI on seasonal draws (N_RESAMPLE_CI)
    fold_preds: dict[str, np.ndarray] = {}
    for k, mdl in enumerate(fold_models):
        fold_preds[f"fold_{k}"] = _batched_resample_predict(
            mdl, t_mat, met_mat, seasonal_idx[:, :N_RESAMPLE_CI], n_draws=N_RESAMPLE_CI, batch_draws=10
        )

    out = sub[
        [
            "station_key",
            "station_name",
            "district",
            "event_time_local",
            "year",
            "month",
            "heating_season",
            target_col,
        ]
    ].copy()
    out = out.rename(columns={target_col: "observed"})
    out["norm_seasonal"] = norm_seasonal
    out["norm_full"] = norm_full
    out["met_anomaly"] = out["observed"] - out["norm_seasonal"]
    for k in range(N_FOLDS):
        out[f"fold_{k}"] = fold_preds[f"fold_{k}"]

    city_monthly = out.groupby(["year", "month"], as_index=False)["norm_full"].mean()
    ts_slope = compute_theil_sen_slope(city_monthly, "norm_full")

    return PollutantRunResult(
        pollutant_col=target_col,
        pollutant=label,
        cv_ablation=cv_ablation,
        full_model=full_model,
        fold_models=fold_models,
        hourly_norm=out,
        theil_sen_annual=ts_slope,
    )
