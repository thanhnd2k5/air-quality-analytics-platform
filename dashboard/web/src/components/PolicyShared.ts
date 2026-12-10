// Shared bits of the "Đánh giá chính sách" page: pollutant names, the words for a change, and the
// figures for the chosen scope (whole city or one station). Every number comes from the policy API.
import type { PolicyOverviewResponse, StationAuditRow } from '../api/policy'
import { fmtNum, fmtSigned } from '../format'

/** Display order of the pollutant switch, tables and charts. */
const ORDER = ['PM2.5', 'PM10', 'SO2', 'NO2', 'CO', 'O3']

const META: Record<string, { label: string; digits: number }> = {
  'PM2.5': { label: 'PM2.5', digits: 1 },
  PM10: { label: 'PM10', digits: 1 },
  SO2: { label: 'SO₂', digits: 1 },
  NO2: { label: 'NO₂', digits: 1 },
  CO: { label: 'CO', digits: 0 },
  O3: { label: 'O₃', digits: 1 },
}

export const UNIT = 'µg/m³'
export const CITY = '0'

export function polLabel(p: string) {
  return META[p]?.label ?? p
}

/** Decimals for a concentration of this pollutant (CO is in the thousands). */
export function polDigits(p: string) {
  return META[p]?.digits ?? 1
}

/** The API's pollutants in display order. */
export function orderPollutants(list: string[]) {
  return [...ORDER.filter((p) => list.includes(p)), ...list.filter((p) => !ORDER.includes(p))]
}

/** "giảm 32,1%" / "tăng 7,0%" / "gần như không đổi (+0,2%)". */
export function changeWords(pct: number, digits = 1) {
  if (Math.abs(pct) < 0.5) return `gần như không đổi (${fmtSigned(pct, digits)}%)`
  return `${pct < 0 ? 'giảm' : 'tăng'} ${fmtNum(Math.abs(pct), digits)}%`
}

/** "−32,1%" */
export function signedPct(v: number | null | undefined, digits = 1) {
  return v == null ? '—' : `${fmtSigned(v, digits)}%`
}

/** "87,6 → 59,5" */
export function levels(from: number, to: number, pollutant: string) {
  const d = polDigits(pollutant)
  return `${fmtNum(from, d)} → ${fmtNum(to, d)}`
}

/** First and last year of the evaluation (2013, 2017). */
export function span(overview: PolicyOverviewResponse) {
  return { first: overview.years[0], last: overview.years[overview.years.length - 1] }
}

export type ScopeFigures = {
  /** Change first → last year after removing the weather, % */
  pct: number
  /** Raw measured change, % */
  obsPct: number
  normFrom: number
  normTo: number
  obsFrom: number
  obsTo: number
  /** Vu et al. (2019), whole city only */
  paperPct: number | null
}

/** Figures for one pollutant: the city scorecard, or one station's row of the station audit. */
export function scopeFigures(
  overview: PolicyOverviewResponse,
  pollutant: string,
  stationKey: string,
  rows: StationAuditRow[] | undefined,
): ScopeFigures | null {
  const card = overview.scorecard.find((s) => s.pollutant === pollutant)
  const paperPct = card?.vu_2019_pct_change ?? null
  if (stationKey === CITY) {
    if (!card) return null
    return {
      pct: card.norm_pct_change_2013_2017,
      obsPct: card.obs_pct_change_2013_2017,
      normFrom: card.norm_2013,
      normTo: card.norm_2017,
      obsFrom: card.observed_2013,
      obsTo: card.observed_2017,
      paperPct,
    }
  }
  const row = rows?.find((r) => String(r.station_key) === stationKey)
  if (!row) return null
  return {
    pct: row.norm_pct_change_2013_2017,
    obsPct: row.obs_pct_change_2013_2017,
    normFrom: row.norm_seasonal_2013,
    normTo: row.norm_seasonal_2017,
    obsFrom: row.observed_2013,
    obsTo: row.observed_2017,
    paperPct,
  }
}

/** Short line key for tooltips (a stroke of the series colour, not a box). */
export function lineKey(color: string, dashed = false) {
  const border = dashed ? `border-top:2px dashed ${color}` : `background:${color};height:2px`
  return `<span style="display:inline-block;width:12px;${border};vertical-align:middle;margin-right:6px"></span>`
}

/** Square key for bar tooltips. */
export function boxKey(color: string) {
  return `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${color};margin-right:6px"></span>`
}
