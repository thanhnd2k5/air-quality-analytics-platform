import { apiGet } from './client'

// H3b: expected hours until a PM2.5 episode ends (/api/alerts/v3/episode_end).

export type EpisodeEndStatus = 'in_episode' | 'run_too_short' | 'not_in_episode' | 'outside_data'

export type EpisodeEndAnswer = {
  status: EpisodeEndStatus
  in_episode: boolean
  message: string
  station_key: number
  station_name: string | null
  time: string
  threshold: number
  min_hours: number
  max_horizon_h: number
  model_version: string | null
  model_label: string | null
  pm25_used: number | null
  pm25_observed: number | null
  substituted: boolean | null
  hours_so_far: number | null
  episode_start: string | null
  pred_median_h: number | null
  pred_lo_h: number | null
  pred_hi_h: number | null
  pred_median_beyond: boolean | null
  pred_hi_beyond: boolean | null
  km_median_h: number | null
  km_median_beyond: boolean | null
  p_ended: { horizon_h: number; p_ended: number }[]
  reason_group: string | null
  reason_group_vi: string | null
  reason_vi: string | null
  reason_contribution_h: number | null
  actual_remaining_h: number | null
  censored: boolean | null
  censor_reason: 'missing' | 'split_end' | null
  known_ongoing_h: number | null
}

export type EpisodeEndMetric = { point: number | null; ci_lo: number | null; ci_hi: number | null }

export type EpisodeEndScores = {
  c_index: EpisodeEndMetric
  brier_6h: EpisodeEndMetric
  brier_12h: EpisodeEndMetric
  brier_24h: EpisodeEndMetric
  median_abs_error_h: EpisodeEndMetric
  within_3h: EpisodeEndMetric
}

export type EpisodeEndLevel = {
  unit: string
  n_episodes: number
  n_hours: number
  model: EpisodeEndScores
  km: EpisodeEndScores
  model_minus_km: EpisodeEndScores
}

export type EpisodeEndSummary = {
  model_version: string
  model_label: string
  split: string
  threshold: number
  min_hours: number
  max_horizon_h: number
  within_hours: number
  station: EpisodeEndLevel
  city: EpisodeEndLevel
  importance: { group: string; group_vi: string; drop_mean: number; share: number }[]
  top_group_vi: string | null
}

/** `time` is a local hour, "2016-12-20T14:00:00". */
export function fetchEpisodeEnd(station: number, time: string) {
  const sp = new URLSearchParams({ station: String(station), time: time.slice(0, 16) })
  return apiGet<EpisodeEndAnswer>(`/api/alerts/v3/episode_end?${sp.toString()}`)
}

export function fetchEpisodeEndSummary() {
  return apiGet<EpisodeEndSummary>('/api/alerts/v3/episode_end/summary')
}
