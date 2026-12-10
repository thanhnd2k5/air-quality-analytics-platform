"""Unit tests for Weather-Normalized Policy Evaluation (src/policy_eval)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.policy_eval.constants import (
    BMEMC_CODE_TO_STATION,
    FEATURES_M0,
    FEATURES_M1,
    FEATURES_M2,
    POLLUTANTS,
    assert_no_leakage,
)
from src.policy_eval.counterfactual import compute_whatif_matrix
from src.policy_eval.extract import derive_relative_humidity
from src.policy_eval.normalize import (
    aggregate_with_fold_ci,
    compute_full_year_normalized,
    compute_theil_sen_slope,
    make_histgb,
)


def test_no_pollutant_or_inventory_leakage_in_feature_sets() -> None:
    for fset in (FEATURES_M0, FEATURES_M1, FEATURES_M2):
        assert_no_leakage(fset)


@pytest.mark.parametrize(
    "bad_col",
    [
        "pm25_ug_m3",
        "pm25_lag_1",
        "pm10_ug_m3",
        "so2_ug_m3",
        "no2_ug_m3",
        "co_ug_m3",
        "o3_ug_m3",
        "edgar_energy_ton",
        "meic_emission",
        "cluster_id",
    ],
)
def test_leakage_guard_rejects_forbidden_columns(bad_col: str) -> None:
    with pytest.raises(AssertionError):
        assert_no_leakage([*FEATURES_M0, bad_col])


def test_bmemc_mapping_covers_12_unique_stations() -> None:
    assert len(BMEMC_CODE_TO_STATION) == 12
    assert len(set(BMEMC_CODE_TO_STATION.values())) == 12
    assert set(BMEMC_CODE_TO_STATION.keys()) == {f"{i:02d}" for i in range(1, 13)}


def test_derive_relative_humidity_bounds_and_saturation() -> None:
    t = pd.Series([20.0, 20.0, 0.0, np.nan])
    d = pd.Series([20.0, 10.0, -5.0, 5.0])
    rh = derive_relative_humidity(t, d)
    assert rh.iloc[0] == pytest.approx(100.0, abs=1e-6)
    assert 40.0 < rh.iloc[1] < 65.0
    assert 0.0 <= rh.iloc[2] <= 100.0
    assert pd.isna(rh.iloc[3])


def test_aggregate_with_fold_ci_identity_and_ordering() -> None:
    df = pd.DataFrame(
        {
            "year": [2013, 2013, 2017, 2017],
            "observed": [100.0, 80.0, 60.0, 50.0],
            "norm_seasonal": [95.0, 85.0, 62.0, 58.0],
            "norm_full": [92.0, 88.0, 60.0, 60.0],
            "met_anomaly": [5.0, -5.0, -2.0, -8.0],
            "fold_0": [94.0, 84.0, 61.0, 57.0],
            "fold_1": [95.0, 85.0, 62.0, 58.0],
            "fold_2": [96.0, 86.0, 63.0, 59.0],
            "fold_3": [94.5, 84.5, 61.5, 57.5],
            "fold_4": [95.5, 85.5, 62.5, 58.5],
        }
    )
    agg = aggregate_with_fold_ci(df, ["year"]).sort_values("year").reset_index(drop=True)
    # Identity: observed - norm_seasonal == met_anomaly
    np.testing.assert_allclose(agg["observed"] - agg["norm_seasonal"], agg["met_anomaly"], atol=1e-9)
    assert (agg["norm_ci95_low"] <= agg["norm_seasonal"]).all()
    assert (agg["norm_seasonal"] <= agg["norm_ci95_high"]).all()


def test_theil_sen_slope_recovers_linear_decline() -> None:
    rows = []
    for yr in range(2013, 2018):
        for mo in range(1, 13):
            t_yr = (yr - 2013) + (mo - 0.5) / 12.0
            rows.append({"year": yr, "month": mo, "norm_full": 90.0 - 7.5 * t_yr})
    res = compute_theil_sen_slope(pd.DataFrame(rows), "norm_full")
    assert res["slope_per_year"] == pytest.approx(-7.5, abs=1e-6)


def test_whatif_diagonal_zero_delta() -> None:
    rng = np.random.default_rng(7)
    n = 480
    rows = []
    for yr in range(2013, 2018):
        base_day = (pd.Timestamp(f"{yr}-01-01") - pd.Timestamp("2013-01-01")).days
        for i in range(n // 5):
            st = (i % 12) + 1
            rows.append(
                {
                    "station_key": st,
                    "station_name": f"S{st}",
                    "district": "D1",
                    "year": yr,
                    "date_unix": base_day + (i % 60),
                    "day_of_year": (i % 60) + 1,
                    "doy_sin": 0.1,
                    "doy_cos": 0.9,
                    "weekday": i % 7,
                    "is_weekend": int((i % 7) >= 5),
                    "hour": i % 24,
                    "temperature_c": float(rng.normal(10, 5)),
                    "dew_point_c": float(rng.normal(2, 5)),
                    "relative_humidity_pct": float(rng.uniform(20, 90)),
                    "pressure_hpa": float(rng.normal(1015, 5)),
                    "rain_mm": 0.0,
                    "wind_speed_m_s": float(rng.uniform(0.5, 6.0)),
                    "wind_u": float(rng.normal(0, 2)),
                    "wind_v": float(rng.normal(0, 2)),
                    "cloud_cover_pct": float(rng.uniform(0, 100)),
                    "boundary_layer_height_m": float(rng.uniform(150, 1200)),
                    "ventilation_coeff": float(rng.uniform(100, 3000)),
                    "wind_speed_mean_6h": float(rng.uniform(0.5, 6.0)),
                    "pbl_mean_6h": float(rng.uniform(150, 1200)),
                    "rain_sum_6h": 0.0,
                    "pressure_delta_6h": float(rng.normal(0, 2)),
                    "wind_speed_mean_24h": float(rng.uniform(0.5, 6.0)),
                    "pbl_mean_24h": float(rng.uniform(150, 1200)),
                    "rh_mean_24h": float(rng.uniform(20, 90)),
                    "hysplit_cluster": (i % 11) + 1,
                    "pm25_ug_m3": float(max(5.0, 110.0 - 8.0 * (yr - 2013) + rng.normal(0, 10))),
                }
            )
    df = pd.DataFrame(rows)
    mdl = make_histgb(FEATURES_M2)
    mdl.fit(df[list(FEATURES_M2)].to_numpy(dtype=np.float32), df["pm25_ug_m3"].to_numpy(dtype=float))
    mat = compute_whatif_matrix(df, "pm25_ug_m3", mdl)
    diag = mat[(mat["scope"] == "city") & (mat["emission_year"] == mat["weather_year"])]
    assert len(diag) == 5
    np.testing.assert_allclose(diag["delta_vs_actual"], 0.0, atol=1e-9)
    assert (diag["delta_hours_ge_115"] == 0).all()


def test_full_year_normalized_removes_seasonality_and_recovers_decline() -> None:
    rng = np.random.default_rng(123)
    rows = []
    for yr in (2013, 2017):
        base_day = (pd.Timestamp(f"{yr}-01-01") - pd.Timestamp("2013-01-01")).days
        for mo in range(1, 13):
            doy = (mo - 1) * 30 + 15
            season_wave = 30.0 * np.cos(2.0 * np.pi * (doy - 15) / 365.25)
            for hr in range(24):
                rows.append(
                    {
                        "station_key": 1,
                        "year": yr,
                        "month": mo,
                        "date_unix": base_day + doy,
                        "day_of_year": doy,
                        "doy_sin": float(np.sin(2.0 * np.pi * (doy - 1) / 365.25)),
                        "doy_cos": float(np.cos(2.0 * np.pi * (doy - 1) / 365.25)),
                        "weekday": 1,
                        "is_weekend": 0,
                        "hour": hr,
                        "temperature_c": float(10.0 - 15.0 * np.cos(2.0 * np.pi * (doy - 15) / 365.25)),
                        "dew_point_c": 2.0,
                        "relative_humidity_pct": 50.0,
                        "pressure_hpa": 1015.0,
                        "rain_mm": 0.0,
                        "wind_speed_m_s": 2.0,
                        "wind_u": 0.0,
                        "wind_v": -2.0,
                        "cloud_cover_pct": 40.0,
                        "boundary_layer_height_m": 500.0,
                        "ventilation_coeff": 1000.0,
                        "wind_speed_mean_6h": 2.0,
                        "pbl_mean_6h": 500.0,
                        "rain_sum_6h": 0.0,
                        "pressure_delta_6h": 0.0,
                        "wind_speed_mean_24h": 2.0,
                        "pbl_mean_24h": 500.0,
                        "rh_mean_24h": 50.0,
                        "hysplit_cluster": 1,
                        "pm25_ug_m3": float(100.0 - 25.0 * (yr == 2017) + season_wave + rng.normal(0, 1.0)),
                    }
                )
    df = pd.DataFrame(rows)
    mdl = make_histgb(FEATURES_M2)
    X_full = df[list(FEATURES_M2)].to_numpy(dtype=np.float32)
    mdl.fit(X_full, df["pm25_ug_m3"].to_numpy(dtype=float))
    pool = {1: np.arange(len(df), dtype=np.int32)}
    nf = compute_full_year_normalized(mdl, df, X_full, pool)
    df["nf"] = nf
    # Within a single day, all hours share identical (station_key, date_unix) full-year normalized value
    day_std = df.groupby(["station_key", "date_unix"])["nf"].std().fillna(0.0)
    assert float(day_std.max()) < 1e-9
    # Full-year normalization should show clear 2017 < 2013 decline without seasonal wave blowup
    m13 = float(df[df["year"] == 2013]["nf"].mean())
    m17 = float(df[df["year"] == 2017]["nf"].mean())
    assert m13 - m17 > 15.0
    assert float(df[df["year"] == 2013]["nf"].std()) < 5.0
