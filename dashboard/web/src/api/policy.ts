import { apiGet } from './client'

export type PollutantScorecardItem = {
  pollutant: string
  observed_2013: number
  observed_2017: number
  norm_2013: number
  norm_2017: number
  met_anomaly_2017: number
  obs_pct_change_2013_2017: number
  norm_pct_change_2013_2017: number
  theil_sen_slope_per_year: number
  theil_sen_ci95_low: number
  theil_sen_ci95_high: number
  vu_2019_pct_change: number
  vu_2019_slope_per_year: number
}

export type AblationRow = {
  pollutant: string
  n_rows: number
  m0_r2: number
  m1_r2: number
  m2_r2: number
  delta_r2_m1_vs_m0: number
  delta_r2_m2_vs_m1: number
  delta_r2_total: number
  m0_mae: number
  m2_mae: number
  m2_bias: number
}

export type PolicyOverviewResponse = {
  created_at: string
  method: string
  span_start: string
  span_end: string
  cv_protocol: string
  feature_count: number
  zero_pollutant_or_edgar_in_features: boolean
  sources: string[]
  pollutants: string[]
  whatif_pollutants: string[]
  years: number[]
  scorecard: PollutantScorecardItem[]
  ablation: AblationRow[]
}

export type MonthlyTrendPoint = {
  year: number
  month: number
  label: string
  n_hours: number
  observed: number
  norm_seasonal: number
  norm_full: number
  met_anomaly: number
  norm_ci95_low: number
  norm_ci95_high: number
  edgar_energy_ton: number | null
  edgar_industry_ton: number | null
  edgar_residential_ton: number | null
  edgar_traffic_ton: number | null
  edgar_key_total_ton: number | null
  meic_emission: number | null
}

export type AnnualAuditPoint = {
  year: number
  n_hours: number
  observed: number
  norm_seasonal: number
  norm_full: number
  met_anomaly: number
  norm_ci95_low: number
  norm_ci95_high: number
  obs_index_2013: number
  norm_index_2013: number
  obs_pct_vs_2013: number
  norm_pct_vs_2013: number
  edgar_energy_index: number | null
  edgar_industry_index: number | null
  edgar_residential_index: number | null
  edgar_traffic_index: number | null
  edgar_key_total_index: number | null
  meic_emission_index: number | null
}

export type PolicyTrendsResponse = {
  pollutant: string
  station_key: number
  station_name: string
  monthly: MonthlyTrendPoint[]
  annual: AnnualAuditPoint[]
}

export type StationAuditRow = {
  station_key: number
  station_name: string
  district: string
  latitude: number | null
  longitude: number | null
  observed_2013: number
  observed_2017: number
  norm_seasonal_2013: number
  norm_seasonal_2017: number
  met_anomaly_2013: number
  met_anomaly_2017: number
  obs_pct_change_2013_2017: number
  norm_pct_change_2013_2017: number
  met_bias_pct_points: number
  edgar_pct_change_2013_2017: number | null
}

export type PolicyStationsResponse = {
  pollutant: string
  stations: StationAuditRow[]
}

export type WhatIfCell = {
  emission_year: number
  weather_year: number
  n_hours: number
  observed_mean: number
  counterfactual_mean: number
  delta_vs_actual: number
  delta_pct_vs_actual: number
  observed_hours_ge_115: number
  counterfactual_hours_ge_115: number
  delta_hours_ge_115: number
  observed_hours_ge_75: number
  counterfactual_hours_ge_75: number
  delta_hours_ge_75: number
}

export type WhatIfStationRow = {
  station_key: number
  station_name: string
  district: string
  observed_mean: number
  counterfactual_mean: number
  delta_vs_actual: number
  delta_pct_vs_actual: number
  observed_hours_ge_115: number
  counterfactual_hours_ge_115: number
  delta_hours_ge_115: number
}

export type PolicyWhatIfResponse = {
  pollutant: string
  emission_year: number
  weather_year: number
  selected_city: WhatIfCell
  matrix: WhatIfCell[]
  stations: WhatIfStationRow[]
}

export function fetchPolicyOverview() {
  return apiGet<PolicyOverviewResponse>('/api/policy/overview')
}

export function fetchPolicyTrends(pollutant: string, stationKey = 0) {
  const qs = new URLSearchParams({ pollutant, station_key: String(stationKey) })
  return apiGet<PolicyTrendsResponse>(`/api/policy/trends?${qs}`)
}

export function fetchPolicyStations(pollutant: string) {
  const qs = new URLSearchParams({ pollutant })
  return apiGet<PolicyStationsResponse>(`/api/policy/stations?${qs}`)
}

export function fetchPolicyWhatIf(pollutant: string, emissionYear: number, weatherYear: number) {
  const qs = new URLSearchParams({
    pollutant,
    emission_year: String(emissionYear),
    weather_year: String(weatherYear),
  })
  return apiGet<PolicyWhatIfResponse>(`/api/policy/whatif?${qs}`)
}
