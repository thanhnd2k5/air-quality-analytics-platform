import { apiGet } from './client'

// Người gác dữ liệu: read from artifacts/quality/guardian via /api/quality/guardian (scripts/run_guardian.py).

export type GuardianScenario = 'real' | 'simulation'
export type Severity = 'Nghiêm trọng' | 'Đáng chú ý' | 'Theo dõi'
export const SEVERITIES: Severity[] = ['Nghiêm trọng', 'Đáng chú ý', 'Theo dõi']

export type GuardianNotification = {
  notification_id: string
  scenario: GuardianScenario
  kind: 'new' | 'escalation'
  issued_at: string
  station_key: number
  station_name: string
  episode_id: string
  episode_start: string
  episode_end: string
  episode_hours: number
  observed_pm25: number | null
  virtual_pm25: number | null
  pm25_used: number | null
  others_min_pm25: number | null
  others_max_pm25: number | null
  detectors: string
  detectors_vi: string
  severity: Severity
  severity_rank: number
  p_raw: number | null
  p_sub: number | null
  delta_p: number | null
  has_model_row: boolean
  action: string
  title: string
  message: string
  fault_id: string
}

export type GuardianNotificationList = {
  scenario: GuardianScenario
  total: number
  counts: Record<Severity, number>
  returned: number
  notifications: GuardianNotification[]
}

export type GuardianSeries = {
  observed: (number | null)[]
  virtual: (number | null)[]
  used: (number | null)[]
  alarm: boolean[]
  detectors: string[]
  p_raw: (number | null)[]
  p_sub: (number | null)[]
  severity: (Severity | null)[]
  injected?: boolean[] | null
}

export type GuardianFault = {
  fault_id: string
  fault_type: string
  fault_vi: string
  station_key: number
  station_name: string
  start: string
  end: string
  n_hours: number
  detected: boolean
  delay_hours: number | null
  first_detectors: string | null
  first_alarm_at: string | null
  notified_at: string | null
  notified_severity: string | null
  injected_pm25_first_hour: number | null
  clean_pm25_first_hour: number | null
  virtual_first_hour: number | null
  max_abs_z_in_fault: number | null
  outcome_vi: string
}

export type GuardianWindow = {
  scenario: GuardianScenario
  simulated: boolean
  label: string | null
  window_start: string
  window_end: string
  hours: string[]
  stations: { station_key: number; station_name: string; series: GuardianSeries }[]
  notifications: GuardianNotification[]
  faults: GuardianFault[]
}

export function fetchGuardianWindow(scenario: GuardianScenario) {
  return apiGet<GuardianWindow>(`/api/quality/guardian/window?scenario=${scenario}`)
}

export function fetchGuardianNotifications(q: {
  scenario?: GuardianScenario
  severity?: Severity | null
  exact?: boolean
  start?: string | null
  end?: string | null
  station?: string | number | null
  limit?: number
}) {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(q)) if (v != null && v !== '') p.set(k, String(v))
  const s = p.toString()
  return apiGet<GuardianNotificationList>(`/api/quality/guardian/notifications${s ? `?${s}` : ''}`)
}
