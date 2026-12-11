import type { AlertV3DeltaCI, AlertV3HorizonCurve } from '../api/alerts'
import { IconArrowDownRight, IconArrowUpRight, IconEqual } from '@tabler/icons-react'
import { fmtNum, fmtPct, fmtSigned } from '../format'
import { INK, STATUS } from '../theme'

/** Share 0–1 → "92,8%"; null → "—". */
export function pct(v: number | null | undefined, digits = 1) {
  return v == null ? '—' : fmtPct(v * 100, digits)
}

/** Whole count, vi-VN: 48781 → "48.781". */
export function count(v: number | null | undefined) {
  return fmtNum(v, 0)
}

/** "2016-12-24T12:00:00" → "24/12/2016 12:00" ("24/12 12:00" with `short`). */
export function fullHour(iso: string | null | undefined, short = false) {
  if (!iso) return '—'
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)}${short ? '' : `/${iso.slice(0, 4)}`} ${iso.slice(11, 16)}`
}

/** API sentences carry "31.4"; the dashboard writes decimals as "31,4" (names like "PM2.5" stay). */
export function viDecimals(text: string) {
  return text.replace(/(?<![A-Za-z\d.,])(\d+)\.(\d{1,2})(?!\d)/g, '$1,$2')
}

export type Tone = 'better' | 'worse' | 'same' | 'unsure'

/** Direction × whether up is good; a change under `same` (same unit as the delta) counts as equal. */
export function toneOf(delta: number | null | undefined, higherIsBetter = true, same = 0): Tone {
  if (delta == null || Math.abs(delta) <= same) return 'same'
  return delta > 0 === higherIsBetter ? 'better' : 'worse'
}

/**
 * Tone from the bootstrap CI of the gain when the API has one: an interval that contains 0 is
 * "unsure" whatever the point estimate says; otherwise the side of 0 decides. No CI → `fallback`.
 */
export function toneOfCI(ci: AlertV3DeltaCI | undefined, higherIsBetter: boolean, fallback: Tone): Tone {
  if (!ci) return fallback
  if (ci.ci_lo <= 0 && ci.ci_hi >= 0) return 'unsure'
  return ci.ci_lo > 0 === higherIsBetter ? 'better' : 'worse'
}

/** "KTC 95%: −0,2 … +0,4 điểm"; `scale` 100 turns shares into points, `digits` the decimals. */
export function ciText(ci: AlertV3DeltaCI | undefined, scale = 1, digits = 1, unit = '') {
  if (!ci) return undefined
  const lo = fmtSigned(ci.ci_lo * scale, digits)
  const hi = fmtSigned(ci.ci_hi * scale, digits)
  return `KTC 95%: ${lo} … ${hi}${unit ? ` ${unit}` : ''}`
}

/** Last horizon whose 95% interval stays above 0, before the curve's end horizon. */
export function lastSureHorizon(curve: AlertV3HorizonCurve) {
  const end = curve.gap_end_horizon ?? Infinity
  const sure = curve.points.filter((p) => p.mode === curve.product_mode && p.gap_positive && p.horizon_h < end)
  return sure.length ? Math.max(...sure.map((p) => p.horizon_h)) : null
}

/** Words, colour and icon of a tone (the colour is never shown alone). */
export const TONE = {
  better: { word: 'tốt hơn', color: STATUS.good, Icon: IconArrowUpRight },
  worse: { word: 'kém hơn', color: STATUS.critical, Icon: IconArrowDownRight },
  same: { word: 'ngang', color: INK.muted, Icon: IconEqual },
  // The 95% interval of the gain contains 0: the point estimate alone does not say which is better.
  unsure: { word: 'chưa chắc khác', color: INK.muted, Icon: IconEqual },
} as const

/** Tooltips that open on hover, keyboard focus and touch. */
export const TIP_EVENTS = { hover: true, focus: true, touch: true }

/** ISO hour without zone → ms, read as UTC so the clock hour is kept as written. */
export const msOf = (iso: string) => Date.parse(`${iso.slice(0, 16)}:00Z`)
