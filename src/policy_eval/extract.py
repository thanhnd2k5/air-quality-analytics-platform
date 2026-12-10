"""Build unified 5-year multi-source panel (2013-2017) for 12 Beijing stations.

Sources fused on grain (station_key, event_time_local):
  1. UCI PRSA 12 CSVs (2013-03-01 .. 2017-02-28) — primary observed pollutants & station weather.
  2. BMEMC 2013-2017 Excel (Vu et al., 2019) — extends 12 stations to 2013-01-17..2013-02-28 and
     2017-03-01..2017-12-31 (CO converted mg/m3 -> ug/m3 via x1000).
  3. Open-Meteo ERA5 API (2013-01-16 .. 2017-12-31) — fills missing UCI weather, provides full 2017
     station-specific weather, cloud_cover_pct, and boundary_layer_height_m (PBL).
  4. HYSPLIT 72h back-trajectory cluster (Vu et al., 2019 CSV) — synoptic air-mass origin (1..11).

External validation inventories (NEVER added to ML input features X):
  - EDGAR HTAP v3 (2013-2017, 12 stations / 9 unique 0.1 deg cells).
  - MEIC Beijing monthly sector emissions (2013-2017, from Vu et al., 2019 CSV).
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

from src.ingestion.openmeteo_client import (
    DEFAULT_BASE_URL,
    DEFAULT_HOURLY_VARIABLES,
    DEFAULT_TIMEZONE,
    DEFAULT_UNITS,
    hourly_to_records,
)
from src.policy_eval.constants import (
    ARTIFACT_DIR,
    BLOCK_DAYS,
    BMEMC_CODE_TO_STATION,
    EDGAR_DIR,
    N_FOLDS,
    OM_FETCH_END,
    OM_FETCH_START,
    OM_REANALYSIS_MODEL,
    POLLUTANTS,
    RAW_BMEMC_DIR,
    RAW_UCI_DIR,
    SPAN_END,
    SPAN_START,
)
from src.processing.transform import transform_uci_csv_bytes
from src.reference.stations import load_stations

OM_FULL_5Y_CACHE = ARTIFACT_DIR / "openmeteo_5y_era5_cache.parquet"
PANEL_5Y_CACHE = ARTIFACT_DIR / "panel_5y.parquet"
BMEMC_LONG_CACHE = ARTIFACT_DIR / "bmemc_long_cache.parquet"


def derive_relative_humidity(temp_c: pd.Series, dew_c: pd.Series) -> pd.Series:
    """Alduchov & Eskridge (1996) Magnus formula matching dbt macros/weather.sql."""
    t = temp_c.astype(float)
    d = dew_c.astype(float)
    valid = t.notna() & d.notna() & (t > -240.0) & (d > -240.0)
    out = pd.Series(np.nan, index=temp_c.index, dtype=float)
    if valid.any():
        gt = (17.625 * t[valid]) / (t[valid] + 243.04)
        gd = (17.625 * d[valid]) / (d[valid] + 243.04)
        out.loc[valid] = (100.0 * np.exp(gd - gt)).clip(0.0, 100.0)
    return out


def _fetch_era5_station(
    *,
    latitude: float,
    longitude: float,
    start_date: str,
    end_date: str,
    hourly: tuple[str, ...],
    max_retries: int = 4,
) -> dict[str, Any]:
    """Fetch homogeneous ECMWF ERA5 hourly series (pinned models=era5 to avoid 2017-01-01 IFS seam)."""
    params = {
        "latitude": f"{latitude:.6f}",
        "longitude": f"{longitude:.6f}",
        "start_date": start_date,
        "end_date": end_date,
        "hourly": ",".join(hourly),
        "timezone": DEFAULT_TIMEZONE,
        "models": OM_REANALYSIS_MODEL,
        **DEFAULT_UNITS,
    }
    url = f"{DEFAULT_BASE_URL}?{urlencode(params)}"
    for attempt in range(max_retries):
        try:
            req = Request(url, headers={"User-Agent": "air-quality-analytics-platform/policy_eval"})
            with urlopen(req, timeout=60) as resp:  # noqa: S310 — Open-Meteo HTTPS API
                return json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError) as exc:
            if attempt == max_retries - 1:
                raise RuntimeError(f"Open-Meteo ERA5 fetch failed after {max_retries} attempts: {exc}") from exc
            time.sleep(2.5 * (attempt + 1))
    raise RuntimeError("Unreachable")


def ensure_openmeteo_5y(*, force_refresh: bool = False) -> pd.DataFrame:
    """Return homogeneous 12-station ECMWF ERA5 weather + PBL for 2013-01-16..2017-12-31."""
    if OM_FULL_5Y_CACHE.exists() and not force_refresh:
        df = pd.read_parquet(OM_FULL_5Y_CACHE)
        df["event_time_local"] = pd.to_datetime(df["event_time_local"])
        print(f"Loaded Open-Meteo ERA5 5y cache: {len(df):,} rows")
        return df

    stations = load_stations()
    hourly_all = (*DEFAULT_HOURLY_VARIABLES, "boundary_layer_height")
    print(f"Fetching homogeneous Open-Meteo ERA5 ({OM_REANALYSIS_MODEL}) for 12 stations ({OM_FETCH_START}..{OM_FETCH_END})...")
    rows: list[pd.DataFrame] = []
    for idx, (name, ref) in enumerate(sorted(stations.items()), start=1):
        payload = _fetch_era5_station(
            latitude=ref.latitude,
            longitude=ref.longitude,
            start_date=OM_FETCH_START,
            end_date=OM_FETCH_END,
            hourly=hourly_all,
        )
        chunk = pd.DataFrame(hourly_to_records(payload))
        chunk["event_time_local"] = pd.to_datetime(chunk["time"])
        chunk["station_key"] = ref.station_id
        rows.append(chunk)
        print(f"    [{idx}/{len(stations)}] Open-Meteo ERA5 {name}: {len(chunk):,} rows")
        time.sleep(0.8)

    full = pd.concat(rows, ignore_index=True).rename(
        columns={
            "temperature_2m": "om_temperature_c",
            "dew_point_2m": "om_dew_point_c",
            "rain": "om_rain_mm",
            "wind_speed_10m": "om_wind_speed_m_s",
            "wind_direction_10m": "om_wind_direction_deg",
            "surface_pressure": "om_pressure_hpa",
            "cloud_cover": "cloud_cover_pct",
            "boundary_layer_height": "boundary_layer_height_m",
        }
    )
    keep = [
        "station_key",
        "event_time_local",
        "om_temperature_c",
        "om_dew_point_c",
        "om_rain_mm",
        "om_wind_speed_m_s",
        "om_wind_direction_deg",
        "om_pressure_hpa",
        "cloud_cover_pct",
        "boundary_layer_height_m",
    ]
    full = full[keep].drop_duplicates(subset=["station_key", "event_time_local"], keep="last")
    full = full.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    full.to_parquet(OM_FULL_5Y_CACHE, index=False)
    print(f"Wrote {OM_FULL_5Y_CACHE} ({len(full):,} rows)")
    return full


def load_bmemc_long(*, force_refresh: bool = False) -> pd.DataFrame:
    """Parse Vu et al. (2019) Excel (12 stations x 6 pollutants, 2013-01-17..2017-12-31) to long form."""
    if BMEMC_LONG_CACHE.exists() and not force_refresh:
        df = pd.read_parquet(BMEMC_LONG_CACHE)
        df["event_time_local"] = pd.to_datetime(df["event_time_local"])
        print(f"Loaded BMEMC long cache: {len(df):,} rows")
        return df

    xlsx_path = RAW_BMEMC_DIR / "Beijing_air_quality_2013_2017.xlsx"
    if not xlsx_path.is_file():
        raise FileNotFoundError(
            f"Missing {xlsx_path} — run `python scripts/download_bmemc_2017.py` first."
        )
    print(f"Parsing {xlsx_path.name} into 12-station long table...")
    raw = pd.read_excel(xlsx_path, na_values=["NA", "NaN", ""])
    raw["event_time_local"] = pd.to_datetime(raw["date"])

    stations = load_stations()
    frames: list[pd.DataFrame] = []
    for code, st_name in BMEMC_CODE_TO_STATION.items():
        ref = stations[st_name]
        st_df = pd.DataFrame(
            {
                "station_key": ref.station_id,
                "station_name": st_name,
                "event_time_local": raw["event_time_local"],
                "bmemc_pm25_ug_m3": pd.to_numeric(raw[f"PM25.{code}"], errors="coerce"),
                "bmemc_pm10_ug_m3": pd.to_numeric(raw[f"PM10.{code}"], errors="coerce"),
                "bmemc_so2_ug_m3": pd.to_numeric(raw[f"SO2.{code}"], errors="coerce"),
                "bmemc_no2_ug_m3": pd.to_numeric(raw[f"NO2.{code}"], errors="coerce"),
                # BMEMC CO is in mg/m3; UCI PRSA CO is in ug/m3 (verified ratio = 1000.0000)
                "bmemc_co_ug_m3": pd.to_numeric(raw[f"CO.{code}"], errors="coerce") * 1000.0,
                "bmemc_o3_ug_m3": pd.to_numeric(raw[f"O3.{code}"], errors="coerce"),
            }
        )
        frames.append(st_df)

    long_df = pd.concat(frames, ignore_index=True)
    # Guard against impossible negative concentrations in raw monitor records
    for col in [c for c in long_df.columns if c.startswith("bmemc_")]:
        long_df.loc[long_df[col] < 0, col] = np.nan

    long_df = long_df.drop_duplicates(subset=["station_key", "event_time_local"], keep="last")
    long_df = long_df.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    long_df.to_parquet(BMEMC_LONG_CACHE, index=False)
    print(f"Wrote {BMEMC_LONG_CACHE} ({len(long_df):,} rows)")
    return long_df


def load_hysplit_and_meic() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read HYSPLIT 72h trajectory cluster (hourly) and MEIC Beijing sector emissions (monthly)."""
    csv_path = RAW_BMEMC_DIR / "data_PM2.5_2013_2017.csv"
    if not csv_path.is_file():
        raise FileNotFoundError(
            f"Missing {csv_path} — run `python scripts/download_bmemc_2017.py` first."
        )
    df = pd.read_csv(csv_path, na_values=["NA", ""])
    df["event_time_local"] = pd.to_datetime(df["date"], format="%d/%m/%Y %H:%M")

    hysplit = df[["event_time_local", "cluster"]].rename(columns={"cluster": "hysplit_cluster"}).copy()
    hysplit["hysplit_cluster"] = pd.to_numeric(hysplit["hysplit_cluster"], errors="coerce")
    hysplit = hysplit.drop_duplicates(subset=["event_time_local"], keep="last")

    df["year"] = df["event_time_local"].dt.year.astype(int)
    df["month"] = df["event_time_local"].dt.month.astype(int)
    meic_cols = ["industry", "heating", "power", "residential", "transportation", "emission"]
    meic = (
        df.groupby(["year", "month"], as_index=False)[meic_cols]
        .mean()
        .rename(columns={c: f"meic_{c}" for c in meic_cols})
    )
    return hysplit, meic


def load_edgar_station_monthly() -> pd.DataFrame:
    """Load all 5 years (2013-2017) of EDGAR HTAP v3 station monthly emissions (external audit only)."""
    frames: list[pd.DataFrame] = []
    for yr in range(2013, 2018):
        p = EDGAR_DIR / f"edgar_station_monthly_all_sectors_{yr}.csv"
        if not p.exists() and yr == 2015:
            p = EDGAR_DIR / "edgar_station_monthly_all_sectors.csv"
        if not p.is_file():
            raise FileNotFoundError(f"Missing EDGAR station CSV for {yr}: {p}")
        frames.append(pd.read_csv(p))
    ed = pd.concat(frames, ignore_index=True)
    if "traffic" not in ed.columns:
        ed["traffic"] = ed["road"] + ed["brake_tyre"]
    ed = ed.rename(
        columns={
            "station": "station_name",
            "energy": "edgar_energy_ton",
            "industry": "edgar_industry_ton",
            "residential": "edgar_residential_ton",
            "road": "edgar_road_ton",
            "brake_tyre": "edgar_brake_tyre_ton",
            "traffic": "edgar_traffic_ton",
        }
    )
    ed["edgar_key_total_ton"] = (
        ed["edgar_energy_ton"]
        + ed["edgar_industry_ton"]
        + ed["edgar_residential_ton"]
        + ed["edgar_traffic_ton"]
    )
    keep = [
        "station_name",
        "year",
        "month",
        "grid_lat",
        "grid_lon",
        "edgar_energy_ton",
        "edgar_industry_ton",
        "edgar_residential_ton",
        "edgar_traffic_ton",
        "edgar_key_total_ton",
    ]
    return ed[keep].sort_values(["station_name", "year", "month"]).reset_index(drop=True)


def _load_uci_all() -> pd.DataFrame:
    stations = load_stations()
    frames: list[pd.DataFrame] = []
    for name, ref in sorted(stations.items()):
        csv_path = RAW_UCI_DIR / f"PRSA_Data_{name}_20130301-20170228.csv"
        if not csv_path.is_file():
            raise FileNotFoundError(f"Missing UCI CSV: {csv_path}")
        df_st = transform_uci_csv_bytes(
            csv_path.read_bytes(),
            name,
            source_file_name=csv_path.name,
            process_time="policy_eval",
        )
        df_st["station_key"] = ref.station_id
        frames.append(df_st)
    uci = pd.concat(frames, ignore_index=True)
    return uci[
        [
            "station_key",
            "station_name",
            "event_time_local",
            *POLLUTANTS,
            "temperature_c",
            "pressure_hpa",
            "dew_point_c",
            "rain_mm",
            "wind_speed_m_s",
            "wind_direction",
        ]
    ].copy()


def build_panel_5y(*, force_refresh: bool = False) -> pd.DataFrame:
    """Build and cache unified 5-year (2013-01-17..2017-12-31) 12-station hourly panel."""
    if PANEL_5Y_CACHE.exists() and not force_refresh:
        df = pd.read_parquet(PANEL_5Y_CACHE)
        df["event_time_local"] = pd.to_datetime(df["event_time_local"])
        print(f"Loaded 5-year panel cache: {len(df):,} rows")
        return df

    stations = load_stations()
    key_to_name = {ref.station_id: name for name, ref in stations.items()}
    key_to_district = {ref.station_id: ref.district for ref in stations.values()}

    om = ensure_openmeteo_5y(force_refresh=force_refresh)
    bmemc = load_bmemc_long(force_refresh=force_refresh)
    hysplit, _ = load_hysplit_and_meic()
    uci = _load_uci_all()

    base = (
        om.merge(uci, on=["station_key", "event_time_local"], how="left")
        .merge(
            bmemc.drop(columns=["station_name"]),
            on=["station_key", "event_time_local"],
            how="left",
        )
        .merge(hysplit, on="event_time_local", how="left")
    )

    base["station_name"] = base["station_key"].map(key_to_name)
    base["district"] = base["station_key"].map(key_to_district)

    # Track provenance: UCI primary (2013-03..2017-02), BMEMC fills pre-Mar 2013 & Mar-Dec 2017
    uci_has_any = base[list(POLLUTANTS)].notna().any(axis=1)
    base["aq_source"] = np.where(uci_has_any, "uci_prsa", "bmemc_vu2019")

    for col in POLLUTANTS:
        bcol = f"bmemc_{col}"
        base[col] = base[col].combine_first(base[bcol]).astype(float)
    base = base.drop(columns=[f"bmemc_{c}" for c in POLLUTANTS])

    # Homogeneous single-source ECMWF ERA5 meteorology across all 5 years (2013-2017).
    # Switching from UCI urban anemometers (~1.7 m/s) to reanalysis (~2.1 m/s) at 2017-03-01
    # or using Open-Meteo best_match (ERA5->IFS seam at 2017-01-01) would inject artificial
    # wind-speed drift and bias 2017 weather-normalized policy estimates.
    base["weather_source"] = "openmeteo_era5"
    base["temperature_c"] = base["om_temperature_c"].astype(float)
    base["pressure_hpa"] = base["om_pressure_hpa"].astype(float)
    base["dew_point_c"] = base["om_dew_point_c"].astype(float)
    base["rain_mm"] = base["om_rain_mm"].astype(float)
    base["wind_speed_m_s"] = base["om_wind_speed_m_s"].astype(float)
    base["relative_humidity_pct"] = derive_relative_humidity(base["temperature_c"], base["dew_point_c"])
    base["cloud_cover_pct"] = base["cloud_cover_pct"].astype(float)
    base["boundary_layer_height_m"] = base["boundary_layer_height_m"].astype(float)

    wind_deg = base["om_wind_direction_deg"].astype(float)
    rad = np.deg2rad(wind_deg.to_numpy(dtype=float))
    spd = base["wind_speed_m_s"].to_numpy(dtype=float)
    base["wind_u"] = -spd * np.sin(rad)
    base["wind_v"] = -spd * np.cos(rad)
    zero_spd = np.isfinite(spd) & (spd == 0.0)
    base.loc[zero_spd, ["wind_u", "wind_v"]] = 0.0
    base["ventilation_coeff"] = base["boundary_layer_height_m"] * base["wind_speed_m_s"]

    # Causal 6h and 24h meteorological aggregates (100% weather, 0% pollutant)
    base = base.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    grp = base.groupby("station_key", sort=False)
    base["wind_speed_mean_6h"] = grp["wind_speed_m_s"].transform(lambda s: s.rolling(6, min_periods=1).mean())
    base["pbl_mean_6h"] = grp["boundary_layer_height_m"].transform(lambda s: s.rolling(6, min_periods=1).mean())
    base["rain_sum_6h"] = grp["rain_mm"].transform(lambda s: s.rolling(6, min_periods=1).sum())
    base["pressure_delta_6h"] = grp["pressure_hpa"].transform(lambda s: s.diff(6))
    base["wind_speed_mean_24h"] = grp["wind_speed_m_s"].transform(lambda s: s.rolling(24, min_periods=1).mean())
    base["pbl_mean_24h"] = grp["boundary_layer_height_m"].transform(lambda s: s.rolling(24, min_periods=1).mean())
    base["rh_mean_24h"] = grp["relative_humidity_pct"].transform(lambda s: s.rolling(24, min_periods=1).mean())

    # Trim to exact 5-year pollutant coverage span (2013-01-17 07:00 .. 2017-12-31 23:00)
    t_start = pd.Timestamp(SPAN_START)
    t_end = pd.Timestamp(SPAN_END)
    base = base[(base["event_time_local"] >= t_start) & (base["event_time_local"] <= t_end)].copy()
    base = base.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)

    # Time & calendar features (kept fixed during resampling)
    origin_day = pd.Timestamp("2013-01-01")
    base["date_unix"] = (base["event_time_local"].dt.normalize() - origin_day).dt.days.astype(int)
    base["day_of_year"] = base["event_time_local"].dt.dayofyear.astype(int)
    angle = 2.0 * math.pi * (base["day_of_year"].to_numpy(dtype=float) - 1.0) / 365.25
    base["doy_sin"] = np.sin(angle)
    base["doy_cos"] = np.cos(angle)
    base["weekday"] = base["event_time_local"].dt.weekday.astype(int)
    base["is_weekend"] = (base["weekday"] >= 5).astype(int)
    base["hour"] = base["event_time_local"].dt.hour.astype(int)
    base["year"] = base["event_time_local"].dt.year.astype(int)
    base["month"] = base["event_time_local"].dt.month.astype(int)

    # Heating season label (Nov-Feb) + Nov-Dec 2017 partial winter
    yr = base["year"].to_numpy()
    mo = base["month"].to_numpy()
    hs = np.full(len(base), "", dtype=object)
    for i in range(len(base)):
        if mo[i] in (11, 12):
            hs[i] = f"{yr[i]}/{str(yr[i] + 1)[-2:]}"
        elif mo[i] in (1, 2):
            hs[i] = f"{yr[i] - 1}/{str(yr[i])[-2:]}"
    base["heating_season"] = hs

    # 14-day contiguous block folds shared across all 12 stations
    base["block_id"] = (base["date_unix"] // BLOCK_DAYS).astype(int)
    base["cv_fold"] = (base["block_id"] % N_FOLDS).astype(int)

    # Homogeneity guard: prevent accidental ERA5->IFS or UCI->reanalysis wind-speed jumps at 2017
    ws_yr = base.groupby("year")["wind_speed_m_s"].mean()
    ratio_17_16 = float(ws_yr.loc[2017] / ws_yr.loc[2016])
    if not (0.85 <= ratio_17_16 <= 1.15):
        raise AssertionError(
            f"Wind-speed homogeneity check failed: 2017/2016 mean ratio = {ratio_17_16:.3f} "
            f"(2016={ws_yr.loc[2016]:.2f}, 2017={ws_yr.loc[2017]:.2f})"
        )

    base = base.drop(columns=[c for c in base.columns if c.startswith("om_")])
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    base.to_parquet(PANEL_5Y_CACHE, index=False)
    print(f"Built 5-year panel: {len(base):,} rows ({base['event_time_local'].min()} .. {base['event_time_local'].max()})")
    return base
