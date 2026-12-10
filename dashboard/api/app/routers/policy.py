"""Weather-Normalized Policy Evaluation & Counterfactual What-If API (/api/policy/*)."""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.artifacts import artifacts_path
from app.coerce import as_float
from app.db import fetch_all, fetch_one, get_db
from app.errors import EmptyMartError
from app.schemas.policy import (
    AblationRow,
    AnnualAuditPoint,
    MonthlyTrendPoint,
    PolicyOverviewResponse,
    PolicyStationsResponse,
    PolicyTrendsResponse,
    PolicyWhatIfResponse,
    PollutantScorecardItem,
    StationAuditRow,
    WhatIfCell,
    WhatIfStationRow,
)

router = APIRouter(prefix="/policy", tags=["policy"])

PollutantCode = Literal["PM2.5", "PM10", "SO2", "NO2", "CO", "O3"]
WhatIfPollutantCode = Literal["PM2.5", "SO2", "NO2", "O3"]
POLLUTANT_ORDER = ["PM2.5", "SO2", "PM10", "CO", "NO2", "O3"]


def _load_lock() -> dict:
    lock_file = artifacts_path() / "policy_eval" / "policy_eval_lock.json"
    if not lock_file.is_file():
        raise EmptyMartError(
            "artifacts/policy_eval/policy_eval_lock.json missing — run scripts/run_policy_eval.py"
        )
    return json.loads(lock_file.read_text(encoding="utf-8"))


@router.get("/overview", response_model=PolicyOverviewResponse)
def policy_overview(db: Session = Depends(get_db)) -> PolicyOverviewResponse:
    lock = _load_lock()
    # Verify mart is populated so health/errors stay consistent with DWH
    chk = fetch_one(db, "SELECT COUNT(*)::int AS n FROM mart.mart_policy_annual_audit")
    if not chk or not chk["n"]:
        raise EmptyMartError("mart.mart_policy_annual_audit is empty")

    scorecard: list[PollutantScorecardItem] = []
    ablation: list[AblationRow] = []
    for pol in POLLUTANT_ORDER:
        sc = lock["scorecard_2013_2017"][pol]
        vu = sc["vu_2019_benchmark"]
        scorecard.append(
            PollutantScorecardItem(
                pollutant=pol,
                observed_2013=float(sc["observed_2013"]),
                observed_2017=float(sc["observed_2017"]),
                norm_2013=float(sc["norm_2013"]),
                norm_2017=float(sc["norm_2017"]),
                met_anomaly_2017=float(sc["met_anomaly_2017"]),
                obs_pct_change_2013_2017=float(sc["obs_pct_change_2013_2017"]),
                norm_pct_change_2013_2017=float(sc["norm_pct_change_2013_2017"]),
                theil_sen_slope_per_year=float(sc["theil_sen_slope_per_year"]),
                theil_sen_ci95_low=float(sc["theil_sen_ci95"][0]),
                theil_sen_ci95_high=float(sc["theil_sen_ci95"][1]),
                vu_2019_pct_change=float(vu["pct_change_2013_2017"]),
                vu_2019_slope_per_year=float(vu["slope_per_year"]),
            )
        )
        cv = lock["cv_ablation"][pol]
        m0 = cv["m0_surface_weather"]
        m1 = cv["m1_plus_openmeteo_pbl_24h"]
        m2 = cv["m2_plus_hysplit_cluster"]
        ablation.append(
            AblationRow(
                pollutant=pol,
                n_rows=int(m2["n_rows"]),
                m0_r2=float(m0["oof_r2"]),
                m1_r2=float(m1["oof_r2"]),
                m2_r2=float(m2["oof_r2"]),
                delta_r2_m1_vs_m0=float(cv["delta_r2_m1_vs_m0"]),
                delta_r2_m2_vs_m1=float(cv["delta_r2_m2_vs_m1"]),
                delta_r2_total=float(cv["delta_r2_m2_vs_m0"]),
                m0_mae=float(m0["oof_mae"]),
                m2_mae=float(m2["oof_mae"]),
                m2_bias=float(m2["oof_bias"]),
            )
        )

    return PolicyOverviewResponse(
        created_at=str(lock["created_at"]),
        method=str(lock["method"]),
        span_start=str(lock["span_start"]),
        span_end=str(lock["span_end"]),
        cv_protocol=str(lock["cv_protocol"]),
        feature_count=int(lock["feature_count"]),
        zero_pollutant_or_edgar_in_features=bool(lock["zero_pollutant_or_edgar_in_features"]),
        sources=list(lock["sources"]),
        pollutants=POLLUTANT_ORDER,
        whatif_pollutants=["PM2.5", "SO2", "NO2", "O3"],
        years=[2013, 2014, 2015, 2016, 2017],
        scorecard=scorecard,
        ablation=ablation,
    )


@router.get("/trends", response_model=PolicyTrendsResponse)
def policy_trends(
    db: Session = Depends(get_db),
    pollutant: PollutantCode = Query("PM2.5"),
    station_key: int = Query(0, ge=0, le=12),
) -> PolicyTrendsResponse:
    scope = "city" if station_key == 0 else "station"
    rows = fetch_all(
        db,
        """
        SELECT
            station_name, year, month, n_hours,
            observed, norm_seasonal, norm_full, met_anomaly,
            norm_ci95_low, norm_ci95_high,
            edgar_energy_ton, edgar_industry_ton, edgar_residential_ton,
            edgar_traffic_ton, edgar_key_total_ton, meic_emission
        FROM mart.mart_policy_monthly_trends
        WHERE pollutant = :pollutant
          AND scope = :scope
          AND station_key = :station_key
        ORDER BY year, month
        """,
        {"pollutant": pollutant, "scope": scope, "station_key": station_key},
    )
    if not rows:
        raise EmptyMartError("mart.mart_policy_monthly_trends has no rows for filter")

    ann_rows = fetch_all(
        db,
        """
        SELECT
            year, n_hours, observed, norm_seasonal, norm_full, met_anomaly,
            norm_ci95_low, norm_ci95_high,
            obs_index_2013, norm_index_2013, obs_pct_vs_2013, norm_pct_vs_2013,
            edgar_energy_index, edgar_industry_index, edgar_residential_index,
            edgar_traffic_index, edgar_key_total_index, meic_emission_index
        FROM mart.mart_policy_annual_audit
        WHERE pollutant = :pollutant
        ORDER BY year
        """,
        {"pollutant": pollutant},
    )

    monthly = [
        MonthlyTrendPoint(
            year=int(r["year"]),
            month=int(r["month"]),
            label=f"{int(r['year'])}-{int(r['month']):02d}",
            n_hours=int(r["n_hours"]),
            observed=float(r["observed"]),
            norm_seasonal=float(r["norm_seasonal"]),
            norm_full=float(r["norm_full"]),
            met_anomaly=float(r["met_anomaly"]),
            norm_ci95_low=float(r["norm_ci95_low"]),
            norm_ci95_high=float(r["norm_ci95_high"]),
            edgar_energy_ton=as_float(r["edgar_energy_ton"]),
            edgar_industry_ton=as_float(r["edgar_industry_ton"]),
            edgar_residential_ton=as_float(r["edgar_residential_ton"]),
            edgar_traffic_ton=as_float(r["edgar_traffic_ton"]),
            edgar_key_total_ton=as_float(r["edgar_key_total_ton"]),
            meic_emission=as_float(r["meic_emission"]),
        )
        for r in rows
    ]
    annual = [
        AnnualAuditPoint(
            year=int(r["year"]),
            n_hours=int(r["n_hours"]),
            observed=float(r["observed"]),
            norm_seasonal=float(r["norm_seasonal"]),
            norm_full=float(r["norm_full"]),
            met_anomaly=float(r["met_anomaly"]),
            norm_ci95_low=float(r["norm_ci95_low"]),
            norm_ci95_high=float(r["norm_ci95_high"]),
            obs_index_2013=float(r["obs_index_2013"]),
            norm_index_2013=float(r["norm_index_2013"]),
            obs_pct_vs_2013=float(r["obs_pct_vs_2013"]),
            norm_pct_vs_2013=float(r["norm_pct_vs_2013"]),
            edgar_energy_index=as_float(r["edgar_energy_index"]),
            edgar_industry_index=as_float(r["edgar_industry_index"]),
            edgar_residential_index=as_float(r["edgar_residential_index"]),
            edgar_traffic_index=as_float(r["edgar_traffic_index"]),
            edgar_key_total_index=as_float(r["edgar_key_total_index"]),
            meic_emission_index=as_float(r["meic_emission_index"]),
        )
        for r in ann_rows
    ]

    return PolicyTrendsResponse(
        pollutant=pollutant,
        station_key=station_key,
        station_name="Toàn Bắc Kinh (12 trạm)" if station_key == 0 else str(rows[0]["station_name"]),
        monthly=monthly,
        annual=annual,
    )


@router.get("/stations", response_model=PolicyStationsResponse)
def policy_stations(
    db: Session = Depends(get_db),
    pollutant: PollutantCode = Query("PM2.5"),
) -> PolicyStationsResponse:
    rows = fetch_all(
        db,
        """
        SELECT
            station_key, station_name, district, latitude, longitude,
            observed_2013, observed_2017, norm_seasonal_2013, norm_seasonal_2017,
            met_anomaly_2013, met_anomaly_2017,
            obs_pct_change_2013_2017, norm_pct_change_2013_2017,
            met_bias_pct_points, edgar_pct_change_2013_2017
        FROM mart.mart_policy_station_audit
        WHERE pollutant = :pollutant
        ORDER BY norm_pct_change_2013_2017 ASC
        """,
        {"pollutant": pollutant},
    )
    if not rows:
        raise EmptyMartError("mart.mart_policy_station_audit is empty")

    return PolicyStationsResponse(
        pollutant=pollutant,
        stations=[
            StationAuditRow(
                station_key=int(r["station_key"]),
                station_name=str(r["station_name"]),
                district=str(r["district"]),
                latitude=as_float(r["latitude"]),
                longitude=as_float(r["longitude"]),
                observed_2013=float(r["observed_2013"]),
                observed_2017=float(r["observed_2017"]),
                norm_seasonal_2013=float(r["norm_seasonal_2013"]),
                norm_seasonal_2017=float(r["norm_seasonal_2017"]),
                met_anomaly_2013=float(r["met_anomaly_2013"]),
                met_anomaly_2017=float(r["met_anomaly_2017"]),
                obs_pct_change_2013_2017=float(r["obs_pct_change_2013_2017"]),
                norm_pct_change_2013_2017=float(r["norm_pct_change_2013_2017"]),
                met_bias_pct_points=float(r["met_bias_pct_points"]),
                edgar_pct_change_2013_2017=as_float(r["edgar_pct_change_2013_2017"]),
            )
            for r in rows
        ],
    )


@router.get("/whatif", response_model=PolicyWhatIfResponse)
def policy_whatif(
    db: Session = Depends(get_db),
    pollutant: WhatIfPollutantCode = Query("PM2.5"),
    emission_year: int = Query(2013, ge=2013, le=2017),
    weather_year: int = Query(2017, ge=2013, le=2017),
) -> PolicyWhatIfResponse:
    mat_rows = fetch_all(
        db,
        """
        SELECT
            emission_year, weather_year, n_hours,
            observed_mean, counterfactual_mean, delta_vs_actual, delta_pct_vs_actual,
            observed_hours_ge_115, counterfactual_hours_ge_115, delta_hours_ge_115,
            observed_hours_ge_75, counterfactual_hours_ge_75, delta_hours_ge_75
        FROM mart.mart_policy_whatif_matrix
        WHERE pollutant = :pollutant AND scope = 'city'
        ORDER BY emission_year, weather_year
        """,
        {"pollutant": pollutant},
    )
    if not mat_rows:
        raise EmptyMartError("mart.mart_policy_whatif_matrix is empty")

    st_rows = fetch_all(
        db,
        """
        SELECT
            station_key, station_name, district,
            observed_mean, counterfactual_mean, delta_vs_actual, delta_pct_vs_actual,
            observed_hours_ge_115, counterfactual_hours_ge_115, delta_hours_ge_115
        FROM mart.mart_policy_whatif_matrix
        WHERE pollutant = :pollutant
          AND scope = 'station'
          AND emission_year = :emission_year
          AND weather_year = :weather_year
        ORDER BY delta_vs_actual DESC
        """,
        {"pollutant": pollutant, "emission_year": emission_year, "weather_year": weather_year},
    )

    matrix = [
        WhatIfCell(
            emission_year=int(r["emission_year"]),
            weather_year=int(r["weather_year"]),
            n_hours=int(r["n_hours"]),
            observed_mean=float(r["observed_mean"]),
            counterfactual_mean=float(r["counterfactual_mean"]),
            delta_vs_actual=float(r["delta_vs_actual"]),
            delta_pct_vs_actual=float(r["delta_pct_vs_actual"]),
            observed_hours_ge_115=int(r["observed_hours_ge_115"]),
            counterfactual_hours_ge_115=int(r["counterfactual_hours_ge_115"]),
            delta_hours_ge_115=int(r["delta_hours_ge_115"]),
            observed_hours_ge_75=int(r["observed_hours_ge_75"]),
            counterfactual_hours_ge_75=int(r["counterfactual_hours_ge_75"]),
            delta_hours_ge_75=int(r["delta_hours_ge_75"]),
        )
        for r in mat_rows
    ]
    selected = next(
        (c for c in matrix if c.emission_year == emission_year and c.weather_year == weather_year),
        matrix[0],
    )
    stations = [
        WhatIfStationRow(
            station_key=int(r["station_key"]),
            station_name=str(r["station_name"]),
            district=str(r["district"]),
            observed_mean=float(r["observed_mean"]),
            counterfactual_mean=float(r["counterfactual_mean"]),
            delta_vs_actual=float(r["delta_vs_actual"]),
            delta_pct_vs_actual=float(r["delta_pct_vs_actual"]),
            observed_hours_ge_115=int(r["observed_hours_ge_115"]),
            counterfactual_hours_ge_115=int(r["counterfactual_hours_ge_115"]),
            delta_hours_ge_115=int(r["delta_hours_ge_115"]),
        )
        for r in st_rows
    ]

    return PolicyWhatIfResponse(
        pollutant=pollutant,
        emission_year=emission_year,
        weather_year=weather_year,
        selected_city=selected,
        matrix=matrix,
        stations=stations,
    )
