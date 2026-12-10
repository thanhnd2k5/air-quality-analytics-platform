"""Constants, column contracts, and strict anti-leakage guards for policy_eval."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = ROOT / "artifacts" / "policy_eval"
RAW_BMEMC_DIR = ROOT / "data" / "raw" / "bmemc"
RAW_UCI_DIR = ROOT / "data" / "raw" / "uci"
EDGAR_DIR = ROOT / "artifacts" / "edgar_poc"
OLD_PBL_CACHE = ROOT / "artifacts" / "forecasting" / "pbl_ablation" / "pbl_panel_cache.parquet"
OLD_POC_OM_CACHE = ARTIFACT_DIR / "poc" / "om_weather_full.parquet"
OLD_POC_PBL_CACHE = ARTIFACT_DIR / "poc" / "pbl_panel_full.parquet"

# 5-year full span aligned with Beijing Clean Air Action Plan (2013-2017)
SPAN_START = "2013-01-17 07:00:00"
SPAN_END = "2017-12-31 23:00:00"
UCI_START = "2013-03-01 00:00:00"
UCI_END = "2017-02-28 23:00:00"
OM_FETCH_START = "2013-01-16"
OM_FETCH_END = "2017-12-31"
OM_REANALYSIS_MODEL = "era5"  # Pin ECMWF ERA5 across 2013-2017 (avoids best_match ERA5->IFS seam at 2017-01-01)

# Verified 1-to-1 match (r >= 0.99997, exact match >= 99.0% on 2015 overlap)
BMEMC_CODE_TO_STATION: dict[str, str] = {
    "01": "Wanshouxigong",
    "02": "Dingling",
    "03": "Dongsi",
    "04": "Tiantan",
    "05": "Nongzhanguan",
    "06": "Guanyuan",
    "07": "Wanliu",
    "08": "Shunyi",
    "09": "Huairou",
    "10": "Changping",
    "11": "Aotizhongxin",
    "12": "Gucheng",
}

POLLUTANTS: tuple[str, ...] = (
    "pm25_ug_m3",
    "pm10_ug_m3",
    "so2_ug_m3",
    "no2_ug_m3",
    "co_ug_m3",
    "o3_ug_m3",
)

POLLUTANT_LABELS: dict[str, str] = {
    "pm25_ug_m3": "PM2.5",
    "pm10_ug_m3": "PM10",
    "so2_ug_m3": "SO2",
    "no2_ug_m3": "NO2",
    "co_ug_m3": "CO",
    "o3_ug_m3": "O3",
}

# Published benchmark from Vu et al. (2019, ACP 19:11303-11314) for transparent comparison
VU_2019_BENCHMARK: dict[str, dict[str, float | str]] = {
    "PM2.5": {"pct_change_2013_2017": -34.0, "slope_per_year": -7.2, "note": "Vu et al. (2019) RF weather-normalized"},
    "PM10": {"pct_change_2013_2017": -24.0, "slope_per_year": -5.0, "note": "Vu et al. (2019) RF weather-normalized"},
    "SO2": {"pct_change_2013_2017": -68.0, "slope_per_year": -3.5, "note": "Vu et al. (2019) RF weather-normalized"},
    "NO2": {"pct_change_2013_2017": -17.0, "slope_per_year": -2.4, "note": "Vu et al. (2019) RF weather-normalized"},
    "CO": {"pct_change_2013_2017": -33.0, "slope_per_year": -120.0, "note": "Vu et al. (2019) RF weather-normalized"},
    "O3": {"pct_change_2013_2017": 12.0, "slope_per_year": 1.5, "note": "Vu et al. (2019) upward O3 trend (+1.5 ug/m3/yr)"},
}

COMPASS_16_DEG: dict[str, float] = {
    "N": 0.0, "NNE": 22.5, "NE": 45.0, "ENE": 67.5,
    "E": 90.0, "ESE": 112.5, "SE": 135.0, "SSE": 157.5,
    "S": 180.0, "SSW": 202.5, "SW": 225.0, "WSW": 247.5,
    "W": 270.0, "WNW": 292.5, "NW": 315.0, "NNW": 337.5,
}

# Group T: Time & station features kept FIXED during meteorological resampling
TIME_STATION_COLS: tuple[str, ...] = (
    "date_unix",
    "day_of_year",
    "doy_sin",
    "doy_cos",
    "weekday",
    "is_weekend",
    "hour",
    "station_key",
)

# Group M0: Surface weather baseline (similar to classic met variables without PBL/HYSPLIT)
MET_COLS_M0: tuple[str, ...] = (
    "temperature_c",
    "dew_point_c",
    "relative_humidity_pct",
    "pressure_hpa",
    "rain_mm",
    "wind_speed_m_s",
    "wind_u",
    "wind_v",
)

# Group M1: Adds Open-Meteo ERA5 boundary layer height (PBL), cloud cover, and 6h/24h met persistence
MET_COLS_M1: tuple[str, ...] = (
    *MET_COLS_M0,
    "cloud_cover_pct",
    "boundary_layer_height_m",
    "ventilation_coeff",
    "wind_speed_mean_6h",
    "pbl_mean_6h",
    "rain_sum_6h",
    "pressure_delta_6h",
    "wind_speed_mean_24h",
    "pbl_mean_24h",
    "rh_mean_24h",
)

# Group M2 (Primary): Adds regional back-trajectory air-mass cluster (HYSPLIT 72h, 1..11)
MET_COLS_M2: tuple[str, ...] = (
    *MET_COLS_M1,
    "hysplit_cluster",
)

FEATURES_M0: tuple[str, ...] = (*TIME_STATION_COLS, *MET_COLS_M0)
FEATURES_M1: tuple[str, ...] = (*TIME_STATION_COLS, *MET_COLS_M1)
FEATURES_M2: tuple[str, ...] = (*TIME_STATION_COLS, *MET_COLS_M2)

CAT_COLS: tuple[str, ...] = ("station_key", "hysplit_cluster")

FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "pm25",
    "pm10",
    "so2",
    "no2",
    "co_",
    "o3",
    "edgar",
    "meic",
    "industry",
    "heating",
    "power",
    "residential",
    "transportation",
    "emission",
    "cluster_id",
)

N_FOLDS = 5
BLOCK_DAYS = 14  # 14-day contiguous blocks shared across all 12 stations (prevents multi-day haze memorization)
N_RESAMPLE_SEASONAL = 40
N_RESAMPLE_FULL = 240  # 20 stratified draws x 12 months per (station_key, date_unix)
N_RESAMPLE_CI = 10
SEASONAL_HALF_WINDOW = 14
RANDOM_STATE = 42
SEVERE_PM25_THRESHOLD = 115.0
MODERATE_PM25_THRESHOLD = 75.0
YEARS_5Y: tuple[int, ...] = (2013, 2014, 2015, 2016, 2017)


def assert_no_leakage(feature_cols: Sequence[str]) -> None:
    """Fail fast if any pollutant, emission inventory, or station-cluster column enters X."""
    bad = [
        c
        for c in feature_cols
        if c.lower().startswith(FORBIDDEN_PREFIXES) or c.lower() in {"co", "so2", "no2", "o3", "pm25", "pm10"}
    ]
    if bad:
        raise AssertionError(f"Leakage guard violated — forbidden feature columns in X: {bad}")
