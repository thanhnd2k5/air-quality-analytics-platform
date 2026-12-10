import { apiGet, apiGetFresh } from './client'

export type ColumnMissing = {
  column: string
  label: string
  kind: string
  missing_at_source: number
  filled: number
  remaining: number
  treatment: string
}

export type PipelineStep = { step: string; status: string; seconds: number | null; error: string | null }

export type PipelineRun = {
  ok: boolean
  finished_at: string | null
  total_seconds: number | null
  scope: string
  steps: PipelineStep[]
}

export type QualitySummary = {
  warehouse: {
    fact_rows: number
    distinct_keys: number
    stations: number
    first_hour: string | null
    last_hour: string | null
  }
  status_counts: { status: string; rows: number }[]
  sources: { source_system: string; rows: number }[]
  loads: { dataset: string; files: number; rows: number; last_loaded_at: string | null }[]
  columns: ColumnMissing[]
  reconcile: {
    ok: boolean
    errors: string[]
    datasets: { dataset: string; source_rows: number | null; target_rows: number | null; stations: number | null }[]
  } | null
  last_run: PipelineRun | null
  last_full_run: PipelineRun | null
  dbt_tests: { passed: number; errors: number; total: number; finished_at: string | null } | null
}

/** Cached like the other pages (the API caches it too, per data version); `fresh` skips the browser copy. */
export function fetchQualitySummary(fresh = false) {
  const path = '/api/quality/summary'
  return fresh ? apiGetFresh<QualitySummary>(path) : apiGet<QualitySummary>(path)
}

export type ServiceCheck = { name: string; role: string; ok: boolean; latency_ms: number; detail: string | null }

/** Live probe of PostgreSQL and MinIO; never cached, so each poll shows the state right now. */
export function fetchServices() {
  return apiGetFresh<{ checked_at: string; services: ServiceCheck[] }>('/api/health/services')
}

// --- H1: máy đo có lúc hỏng — giám sát trạm đo bằng trạm ảo (plan v3 §3.6) -----------------
// Data change only when the pipeline reloads them, so these use the memoised apiGet.

export type QualityMode = 'causal' | 'offline'

export type AlarmReason = {
  reason_code: string
  reason_name_vi: string
  reason_description_vi: string
  is_alarm: boolean
  sort_order: number
}

export type AlarmHour = {
  station_key: number
  station_name: string
  event_time_local: string
  mode: QualityMode
  reason_codes: string[]
  reason_names: string[]
  is_alarm: boolean
  alarm_episode_id: string | null
  observed_pm25: number | null
  virtual_pm25: number | null
  z: number | null
}

export type AlarmList = {
  mode: QualityMode
  station_key: number | null
  start: string | null
  end: string | null
  reason_codes: string[]
  include_soft: boolean
  sort: 'time' | 'abs_z'
  total: number
  rows: AlarmHour[]
}

export type AlarmSummary = {
  mode: QualityMode
  first_hour: string | null
  last_hour: string | null
  reasons: AlarmReason[]
  totals: {
    alarm_rows: number
    alarm_station_hours: number
    alarm_episodes: number
    soft_station_hours: number
    stations_with_alarm: number
  }
  by_reason: { reason_code: string; flag_hours: number; episodes: number }[]
  by_station: {
    station_key: number
    station_name: string
    alarm_station_hours: number
    alarm_episodes: number
    soft_station_hours: number
  }[]
  /** reason_code 'ALL' = union of the alarm reasons (distinct hours / episodes). */
  months: { station_key: number; year: number; month: number; reason_code: string; flag_hours: number; episodes: number }[]
}

export type VirtualPoint = {
  event_time_local: string
  observed_pm25: number | null
  virtual_pm25: number | null
  z: number | null
  pm25_used: number | null
  causal_alarm: boolean
  causal_reasons: string[]
  offline_alarm: boolean
  offline_reasons: string[]
  pm25_gt_pm10: boolean
  data_quality_status: string | null
}

export type VirtualSeries = {
  station_key: number
  station_name: string
  start: string
  end: string
  max_hours: number
  truncated: boolean
  causal_alarm_hours: number
  offline_alarm_hours: number
  points: VirtualPoint[]
  others: { station_key: number; station_name: string; observed_pm25: (number | null)[] }[]
}

function query(params: Record<string, string | number | boolean | null | undefined>) {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v != null && v !== '') q.set(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}

export function fetchAlarmSummary(mode: QualityMode) {
  return apiGet<AlarmSummary>(`/api/quality/alarms/summary${query({ mode })}`)
}

export type AlarmQuery = {
  mode: QualityMode
  station?: number | null
  start?: string | null
  end?: string | null
  /** Comma-separated reason codes, e.g. 'SPIKE_DROP,SPIKE_UP'. */
  reason?: string | null
  /** Needed to list the soft PM25_GT_PM10 flag. */
  include_soft?: boolean
  sort?: 'time' | 'abs_z'
  limit?: number
}

export function fetchAlarms(q: AlarmQuery) {
  return apiGet<AlarmList>(`/api/quality/alarms${query({ ...q })}`)
}

/** Window is capped server-side (31 days); omitted bounds open the 20/12/2016 Wanshouxigong case. */
export function fetchVirtual(q: { station?: number | null; start?: string | null; end?: string | null }) {
  return apiGet<VirtualSeries>(`/api/quality/virtual${query({ ...q })}`)
}
