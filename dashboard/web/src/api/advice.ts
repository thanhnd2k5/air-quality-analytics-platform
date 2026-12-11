import { apiGet } from './client'

// Lời khuyên theo nhóm người + khung giờ an toàn ngày mai: read from artifacts/advice via
// /api/advice (scripts/run_advice.py). Every number on the page comes from these files.

export type GroupKey = 'healthy' | 'children' | 'elderly' | 'asthma'
export const GROUP_KEYS: GroupKey[] = ['healthy', 'children', 'elderly', 'asthma']

export type CI = { point: number | null; ci: [number | null, number | null] }

export type AdviceTestRow = {
  horizon_h: string
  cut: number | null
  target_reached_val: boolean | null
  recall: CI | null
  precision: CI | null
  false_alarm_rate: CI | null
  false_alarms: CI | null
  missed_unsafe: CI | null
  n_rows: number
}

export type AdviceWindowEval = {
  methods: Record<string, Record<string, CI | null>>
  pairs: Record<string, Record<string, CI | null>>
  share_truly_safe: CI | null
  n_slots: number
  merged: Record<string, { share_windows_fully_safe: number | null; n_windows: number; mean_safe_hours_called_per_day: number | null }>
}

export type AdviceGroup = {
  key: GroupKey
  label_vi: string
  unsafe_min_level: number
  band_vi: string
  rule: string
  rule_vi: string
  recall_target: number | null
  why_vi: string
  advice_vi: string[]
  val: { horizon_h: number; cut: number; recall: number; precision: number | null; false_alarm_rate: number }[]
  test: AdviceTestRow[]
  windows: Record<'slot' | 'target_hour', AdviceWindowEval>
}

export type AdviceGroups = {
  generated_at_utc: string
  model_version: string
  score_variant: string
  decision_hour: number
  slot_hours: number
  horizons: number[]
  primary_truth: 'slot' | 'target_hour'
  levels: { level: number; name_vi: string; range: string; hj633: string }[]
  baselines: { key: string; label_vi: string; rule_vi: string }[]
  bootstrap: Record<string, number>
  test_period: { first_day: string; last_day: string }
  stations: { station_key: number; station_name: string }[]
  groups: AdviceGroup[]
  sources: { key: string; label: string; note: string }[]
  disclaimer_vi: string
  safe_meaning_vi: string
  caveats_vi: string[]
}

export type AdviceSlot = {
  h: number
  start_hour: number
  available: boolean
  pred_level: number | null
  p_levels: number[] | null
  obs_max_level: number | null
  obs_max_pm25: number | null
  obs_n_hours: number | null
}

export type AdviceGroupDay = {
  p_unsafe: (number | null)[]
  unsafe: (boolean | null)[]
  truth_unsafe: (boolean | null)[]
  advice_level: (number | null)[]
  windows: [number, number][]
  truth_windows: [number, number][]
}

export type AdviceSafeHours = {
  station_key: number
  station_name: string
  decision_hour: number
  date: string
  issued_at: string
  pm25_at_issue: number | null
  is_default: boolean
  default_rule_vi: string
  first_date: string
  last_date: string
  slots: AdviceSlot[]
  groups: Record<GroupKey, AdviceGroupDay>
}

export function fetchAdviceGroups() {
  return apiGet<AdviceGroups>('/api/advice/groups')
}

export function fetchSafeHours(station: string | number, date?: string | null) {
  const p = new URLSearchParams({ station: String(station) })
  if (date) p.set('date', date)
  return apiGet<AdviceSafeHours>(`/api/advice/safe-hours?${p.toString()}`)
}
