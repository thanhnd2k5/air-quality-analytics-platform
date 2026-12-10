// Shared bits of the "Máy đo hỏng" page (station-quality monitor): reason labels and colours,
// filters, and small date helpers. Colours are theme status tokens, always shown beside a label.
import { NEUTRAL_SERIES, STATUS } from '../theme'

export type ReasonStyle = { label: string; color: string; muted?: boolean }

/** Reason code → label and dot colour. SPIKE_DROP / SPIKE_UP share one label (direction in SPIKE_DIRECTION). */
export const REASON: Record<string, ReasonStyle> = {
  SPIKE_DROP: { label: 'Tụt/nhảy bất thường', color: STATUS.critical },
  SPIKE_UP: { label: 'Tụt/nhảy bất thường', color: STATUS.critical },
  STUCK: { label: 'Đứng số', color: STATUS.serious },
  DRIFT: { label: 'Lệch dần', color: STATUS.warning },
  PM25_GT_PM10: { label: 'PM2.5 > PM10', color: NEUTRAL_SERIES.soft, muted: true },
}

export function reasonStyle(code: string): ReasonStyle {
  return REASON[code] ?? { label: code, color: NEUTRAL_SERIES.soft }
}

/** Direction note shown beside the shared "Tụt/nhảy" label. */
export const SPIKE_DIRECTION: Record<string, string> = { SPIKE_DROP: 'tụt', SPIKE_UP: 'nhảy' }

/** 'Tụt/nhảy bất thường (tụt), Đứng số' */
export function reasonText(codes: string[]) {
  return codes
    .map((c) => `${reasonStyle(c).label}${SPIKE_DIRECTION[c] ? ` (${SPIKE_DIRECTION[c]})` : ''}`)
    .join(', ')
}

/** The warehouse's own flag on the hour (same words as the "Chất lượng dữ liệu" page). */
export const WAREHOUSE_FLAG: Record<string, string> = {
  OK: 'Đủ số đo',
  MISSING_MEASUREMENT: 'Thiếu số đo',
  SUSPECT_CAP: 'Chạm trần thiết bị',
}

export type ReasonGroup = 'ALARM' | 'SPIKE' | 'STUCK' | 'DRIFT' | 'SOFT'

/** Reason codes behind each filter value; ALARM = every alarm reason (soft flag excluded). */
export const REASON_GROUP_CODES: Record<ReasonGroup, string[] | null> = {
  ALARM: null,
  SPIKE: ['SPIKE_DROP', 'SPIKE_UP'],
  STUCK: ['STUCK'],
  DRIFT: ['DRIFT'],
  SOFT: ['PM25_GT_PM10'],
}

export const REASON_GROUPS: { value: ReasonGroup; label: string }[] = [
  { value: 'ALARM', label: 'Mọi lý do' },
  { value: 'SPIKE', label: REASON.SPIKE_DROP.label },
  { value: 'STUCK', label: REASON.STUCK.label },
  { value: 'DRIFT', label: REASON.DRIFT.label },
  { value: 'SOFT', label: `${REASON.PM25_GT_PM10.label} (cờ mềm)` },
]

/** Filter of the suspect-hours list (also set by a click on the station × month table). */
export type AlarmFilter = { station: number | null; group: ReasonGroup; start: string | null; end: string | null }

export const ALL_ALARMS: AlarmFilter = { station: null, group: 'ALARM', start: null, end: null }

export type AlarmSort = 'abs_z' | 'time'

function pad(n: number) {
  return String(n).padStart(2, '0')
}

/** '2016-12-20T15:00:00' → '20/12/2016 15:00' (local wall time, as stored). */
export function fmtHour(iso: string | null | undefined) {
  if (!iso) return '—'
  return `${fmtDay(iso)} ${iso.slice(11, 16)}`
}

/** '2016-12-20…' → '20/12/2016'. */
export function fmtDay(iso: string) {
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`
}

/** Days in a month (month 1-12). */
export function daysInMonth(year: number, month: number) {
  return new Date(year, month, 0).getDate()
}

/** First and last day of a month as ISO days. */
export function monthBounds(year: number, month: number): [string, string] {
  return [`${year}-${pad(month)}-01`, `${year}-${pad(month)}-${pad(daysInMonth(year, month))}`]
}

/**
 * What the observed-vs-virtual chart shows. null station/start = the API default case
 * (Wanshouxigong 19–21/12/2016); `hour` = the hour picked from the list, marked on the chart.
 */
export type VirtualFocus = { station: number | null; start: string | null; hours: number; hour: string | null }

export const DEFAULT_FOCUS: VirtualFocus = { station: null, start: null, hours: 72, hour: null }

/** Label of the default case (the API's default window holds this flagged hour). */
export const DEFAULT_CASE_LABEL = 'Ca 20/12/2016'
