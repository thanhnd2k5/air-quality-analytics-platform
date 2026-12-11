// Người gác dữ liệu: helpers shared by components/Guardian.tsx and the pages.
import { useEffect, useState } from 'react'
import { fetchGuardianWindow, type GuardianScenario, type GuardianWindow, type Severity } from '../api/guardian'
import { NEUTRAL_SERIES, STATUS } from '../theme'

export const SEVERITY_COLOR: Record<Severity, string> = {
  'Nghiêm trọng': STATUS.critical,
  'Đáng chú ý': STATUS.serious,
  'Theo dõi': NEUTRAL_SERIES.soft,
}

export const SIM_LABEL_FALLBACK = 'Mô phỏng: lỗi được tiêm có chủ đích'

export const fmt = (n: number | null | undefined) => (n == null ? '—' : Math.round(n).toLocaleString('vi-VN'))
export const pct = (p: number | null | undefined) =>
  p == null ? '—' : `${(p * 100).toLocaleString('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`

/** '2016-12-20T15:00:00' or '2016-12-20 15:00:00' -> '15:00 20/12' */
export function hourShort(iso: string) {
  const s = iso.replace(' ', 'T')
  return `${s.slice(11, 16)} ${s.slice(8, 10)}/${s.slice(5, 7)}`
}

export const toIso = (s: string) => s.replace(' ', 'T').slice(0, 19)

/** Both scenarios of the 18-21/12/2016 window, fetched once each. */
export function useGuardianWindow(scenario: GuardianScenario) {
  const [state, setState] = useState<{ key: GuardianScenario; data: GuardianWindow | null; error: string | null } | null>(
    null,
  )
  useEffect(() => {
    let alive = true
    fetchGuardianWindow(scenario)
      .then((data) => {
        if (alive) setState({ key: scenario, data, error: null })
      })
      .catch((e: unknown) => {
        if (alive) setState({ key: scenario, data: null, error: e instanceof Error ? e.message : 'Không đọc được' })
      })
    return () => {
      alive = false
    }
  }, [scenario])
  const ready = state?.key === scenario
  return { data: ready ? state.data : null, error: ready ? state.error : null, loading: !ready }
}

