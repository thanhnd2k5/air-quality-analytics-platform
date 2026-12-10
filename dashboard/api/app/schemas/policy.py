"""Pydantic response models for Weather-Normalized Policy Evaluation (/api/policy/*)."""

from __future__ import annotations

from pydantic import BaseModel


class PollutantScorecardItem(BaseModel):
    pollutant: str
    observed_2013: float
    observed_2017: float
    norm_2013: float
    norm_2017: float
    met_anomaly_2017: float
    obs_pct_change_2013_2017: float
    norm_pct_change_2013_2017: float
    theil_sen_slope_per_year: float
    theil_sen_ci95_low: float
    theil_sen_ci95_high: float
    vu_2019_pct_change: float
    vu_2019_slope_per_year: float


class AblationRow(BaseModel):
    pollutant: str
    n_rows: int
    m0_r2: float
    m1_r2: float
    m2_r2: float
    delta_r2_m1_vs_m0: float
    delta_r2_m2_vs_m1: float
    delta_r2_total: float
    m0_mae: float
    m2_mae: float
    m2_bias: float


class PolicyOverviewResponse(BaseModel):
    created_at: str
    method: str
    span_start: str
    span_end: str
    cv_protocol: str
    feature_count: int
    zero_pollutant_or_edgar_in_features: bool
    sources: list[str]
    pollutants: list[str]
    whatif_pollutants: list[str]
    years: list[int]
    scorecard: list[PollutantScorecardItem]
    ablation: list[AblationRow]


class MonthlyTrendPoint(BaseModel):
    year: int
    month: int
    label: str
    n_hours: int
    observed: float
    norm_seasonal: float
    norm_full: float
    met_anomaly: float
    norm_ci95_low: float
    norm_ci95_high: float
    edgar_energy_ton: float | None = None
    edgar_industry_ton: float | None = None
    edgar_residential_ton: float | None = None
    edgar_traffic_ton: float | None = None
    edgar_key_total_ton: float | None = None
    meic_emission: float | None = None


class AnnualAuditPoint(BaseModel):
    year: int
    n_hours: int
    observed: float
    norm_seasonal: float
    norm_full: float
    met_anomaly: float
    norm_ci95_low: float
    norm_ci95_high: float
    obs_index_2013: float
    norm_index_2013: float
    obs_pct_vs_2013: float
    norm_pct_vs_2013: float
    edgar_energy_index: float | None = None
    edgar_industry_index: float | None = None
    edgar_residential_index: float | None = None
    edgar_traffic_index: float | None = None
    edgar_key_total_index: float | None = None
    meic_emission_index: float | None = None


class PolicyTrendsResponse(BaseModel):
    pollutant: str
    station_key: int
    station_name: str
    monthly: list[MonthlyTrendPoint]
    annual: list[AnnualAuditPoint]


class StationAuditRow(BaseModel):
    station_key: int
    station_name: str
    district: str
    latitude: float | None = None
    longitude: float | None = None
    observed_2013: float
    observed_2017: float
    norm_seasonal_2013: float
    norm_seasonal_2017: float
    met_anomaly_2013: float
    met_anomaly_2017: float
    obs_pct_change_2013_2017: float
    norm_pct_change_2013_2017: float
    met_bias_pct_points: float
    edgar_pct_change_2013_2017: float | None = None


class PolicyStationsResponse(BaseModel):
    pollutant: str
    stations: list[StationAuditRow]


class WhatIfCell(BaseModel):
    emission_year: int
    weather_year: int
    n_hours: int
    observed_mean: float
    counterfactual_mean: float
    delta_vs_actual: float
    delta_pct_vs_actual: float
    observed_hours_ge_115: int
    counterfactual_hours_ge_115: int
    delta_hours_ge_115: int
    observed_hours_ge_75: int
    counterfactual_hours_ge_75: int
    delta_hours_ge_75: int


class WhatIfStationRow(BaseModel):
    station_key: int
    station_name: str
    district: str
    observed_mean: float
    counterfactual_mean: float
    delta_vs_actual: float
    delta_pct_vs_actual: float
    observed_hours_ge_115: int
    counterfactual_hours_ge_115: int
    delta_hours_ge_115: int


class PolicyWhatIfResponse(BaseModel):
    pollutant: str
    emission_year: int
    weather_year: int
    selected_city: WhatIfCell
    matrix: list[WhatIfCell]
    stations: list[WhatIfStationRow]
