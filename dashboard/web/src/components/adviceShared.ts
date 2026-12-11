import { useEffect, useState } from 'react'
import {
  GROUP_KEYS,
  fetchAdviceGroups,
  fetchSafeHours,
  type AdviceGroups,
  type AdviceSafeHours,
  type CI,
  type GroupKey,
} from '../api/advice'
import type { AlertV3DeltaCI } from '../api/alerts'

export const GROUP_SHORT: Record<GroupKey, string> = {
  healthy: 'Người khỏe mạnh',
  children: 'Trẻ em',
  elderly: 'Người cao tuổi',
  asthma: 'Người bị hen',
}

export function isGroupKey(v: string | null | undefined): v is GroupKey {
  return v != null && (GROUP_KEYS as string[]).includes(v)
}

const hh = (h: number) => `${String(h).padStart(2, '0')}:00`

/** 6 → "06:00–09:00". */
export function slotText(start: number, hours = 3) {
  return `${hh(start)}–${hh(start + hours)}`
}

/** [[6, 12], [18, 21]] → "06:00–12:00, 18:00–21:00". */
export function windowsText(windows: [number, number][]) {
  return windows.map(([a, b]) => `${hh(a)}–${hh(b)}`).join(', ')
}

/** "2016-10-12" → "12/10/2016". */
export function dayText(iso: string) {
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`
}

/** "2016-10-11T21:00" → "21:00 11/10". */
export function issuedText(iso: string) {
  return `${iso.slice(11, 16)} ${iso.slice(8, 10)}/${iso.slice(5, 7)}`
}

/** The next calendar day of an ISO day or hour. */
export function nextDay(iso: string) {
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + 1)
  return d.toISOString().slice(0, 10)
}

/** A bootstrap CI of a difference, in the shape the alert KPI helpers take. */
export function asDelta(ci: CI | null | undefined): AlertV3DeltaCI | undefined {
  if (!ci || ci.point == null || ci.ci[0] == null || ci.ci[1] == null) return undefined
  return { versus: '', delta: ci.point, ci_lo: ci.ci[0], ci_hi: ci.ci[1] }
}

/** /api/advice/groups, fetched once (apiGet memoises it for the session). */
export function useAdviceGroups() {
  const [state, setState] = useState<{ data: AdviceGroups | null; error: string | null } | null>(null)
  useEffect(() => {
    let alive = true
    fetchAdviceGroups()
      .then((data) => alive && setState({ data, error: null }))
      .catch((e: unknown) => alive && setState({ data: null, error: e instanceof Error ? e.message : String(e) }))
    return () => {
      alive = false
    }
  }, [])
  return { data: state?.data ?? null, error: state?.error ?? null, loading: state == null }
}

/** One station × day of tomorrow's slots; `date` null = the API's default day (fixed rule). */
export function useSafeHours(station: string | number | null, date: string | null) {
  const key = `${station ?? ''}|${date ?? ''}`
  const [state, setState] = useState<{ key: string; data: AdviceSafeHours | null; error: string | null } | null>(null)
  useEffect(() => {
    if (station == null) return
    let alive = true
    const k = `${station}|${date ?? ''}`
    fetchSafeHours(station, date)
      .then((data) => alive && setState({ key: k, data, error: null }))
      .catch((e: unknown) => alive && setState({ key: k, data: null, error: e instanceof Error ? e.message : String(e) }))
    return () => {
      alive = false
    }
  }, [station, date])
  const ready = state?.key === key
  return {
    data: ready ? state.data : null,
    // keep the last strip on screen (dimmed) while the next one loads
    previous: state?.data ?? null,
    error: ready ? state.error : null,
    loading: !ready,
  }
}
