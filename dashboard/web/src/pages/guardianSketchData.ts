// SKETCH ONLY ("Bản phác thảo – số giả lập"). Simulated data for the "Người gác dữ liệu" flow so the
// team can review the layout before real numbers are wired in. Nothing here is read from or written
// to artifacts; every number on the sketch page is generated below from a fixed seed.
// The detectors, the alert model and the thresholds are toy stand-ins, NOT the frozen H1 ones.

export const SKETCH_SEED = 20161220
export const HOURS = 72
export const ALERT_THRESHOLD = 115

export type SketchStation = { id: string; name: string; factor: number }

export const STATIONS: SketchStation[] = [
  { id: 'A', name: 'Trạm A', factor: 1.1 },
  { id: 'B', name: 'Trạm B', factor: 0.95 },
  { id: 'C', name: 'Trạm C', factor: 0.8 },
  { id: 'D', name: 'Trạm D', factor: 1.0 },
]

export type Severity = 'critical' | 'notable' | 'watch'
export const SEVERITY_LABEL: Record<Severity, string> = {
  critical: 'Nghiêm trọng',
  notable: 'Đáng chú ý',
  watch: 'Theo dõi',
}
export const SEVERITY_RULE: Record<Severity, string> = {
  critical: 'đổi quyết định cảnh báo',
  notable: 'xác suất cảnh báo chênh ≥ 0,2',
  watch: 'còn lại',
}

export type Detector = 'drop' | 'jump' | 'stuck'
export const DETECTOR_LABEL: Record<Detector, string> = {
  drop: 'Tụt bất thường',
  jump: 'Nhảy bất thường',
  stuck: 'Đứng số',
}

/** The four built-in situations (what was injected, and what the guardian should do). */
export type Scenario = {
  key: string
  title: string
  station: string
  start: number
  end: number
  expect: 'flag' | 'no_flag'
  expectText: string
}

export const SCENARIOS: Scenario[] = [
  { key: 'drop', title: 'Máy tụt số', station: 'A', start: 34, end: 34, expect: 'flag', expectText: 'Phải báo: số rơi về 3 trong khi các trạm khác vẫn cao' },
  { key: 'stuck', title: 'Máy kẹt số', station: 'B', start: 22, end: 29, expect: 'flag', expectText: 'Phải báo: số đứng yên 8 giờ trong khi bụi đang lên' },
  { key: 'jump', title: 'Máy nhảy vọt', station: 'C', start: 50, end: 50, expect: 'flag', expectText: 'Phải báo: số gấp 4 lần trong một giờ, trạm khác không đổi' },
  { key: 'clean_drop', title: 'Máy tụt số lúc trời sạch', station: 'D', start: 7, end: 7, expect: 'flag', expectText: 'Phải báo nhưng mức nhẹ: số sai không đổi quyết định cảnh báo' },
  { key: 'city', title: 'Cả thành phố cùng tăng', station: '*', start: 58, end: 66, expect: 'no_flag', expectText: 'KHÔNG được báo: mọi trạm cùng tăng gấp 3, máy vẫn đúng' },
]

export type HourRow = {
  t: number
  station: string
  raw: number
  virtual: number
  othersMin: number
  othersMax: number
  flagged: boolean
  detectors: Detector[]
  used: number
  pRaw: number
  pUsed: number
  severity: Severity | null
}

export type Notification = {
  id: string
  station: string
  t: number
  tEnd: number
  /** true when this message raises the level of an earlier message about the same run. */
  escalation: boolean
  severity: Severity
  detectors: Detector[]
  raw: number
  virtual: number
  othersMin: number
  othersMax: number
  pRaw: number
  pUsed: number
  action: string
  text: string
}

export type Sketch = { rows: Record<string, HourRow[]>; notifications: Notification[] }

// mulberry32: small deterministic PRNG so the sketch looks the same on every load.
function rng(seed: number) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export function hourLabel(t: number) {
  const day = Math.floor(t / 24) + 1
  return `Ngày ${day} ${String(t % 24).padStart(2, '0')}:00`
}

/** Toy alert model: chance that PM2.5 at t+1 is ≥ 115, from the value it is given at t. */
export function alertProb(value: number) {
  return 1 / (1 + Math.exp(-(value - 110) / 12))
}

function severityOf(pRaw: number, pUsed: number): Severity {
  if (pRaw >= 0.5 !== pUsed >= 0.5) return 'critical'
  if (Math.abs(pUsed - pRaw) >= 0.2) return 'notable'
  return 'watch'
}

const ACTION: Record<Severity, string> = {
  critical: 'Kiểm tra máy ngay; cảnh báo tạm dùng số ước lượng',
  notable: 'Tạm dùng số ước lượng; kiểm tra máy trong ngày',
  watch: 'Theo dõi thêm',
}

function fmt(n: number) {
  return Math.round(n).toLocaleString('vi-VN')
}

function pct(p: number) {
  return `${Math.round(p * 100)}%`
}

export function buildSketch(seed = SKETCH_SEED): Sketch {
  const r = rng(seed)
  // City signal: a slow episode (rises on day 2) plus a daily cycle.
  const city = Array.from({ length: HOURS }, (_, t) => {
    const episode = 55 + 70 * Math.exp(-(((t - 34) / 10) ** 2))
    const daily = 12 * Math.sin(((t % 24) - 3) / 24 * 2 * Math.PI)
    return episode + daily
  })
  const city3x = (t: number) => (t >= 58 && t <= 66 ? 3 : 1)

  // True value and measured value per station.
  const truth: Record<string, number[]> = {}
  const raw: Record<string, number[]> = {}
  for (const s of STATIONS) {
    truth[s.id] = city.map((c, t) => Math.max(5, c * s.factor * city3x(t) * (1 + 0.08 * (r() - 0.5) * 2)))
    raw[s.id] = truth[s.id].map((v) => Math.round(v))
  }
  // Injected faults.
  raw.A[34] = 3 // drop, at the top of the episode
  for (let t = 22; t <= 29; t++) raw.B[t] = raw.B[22] // stuck for 8 hours while PM2.5 rises
  raw.C[50] = Math.round(truth.C[50] * 4) // jump ×4
  raw.D[7] = 2 // drop on a clean morning: wrong, but it changes no alert

  const rows: Record<string, HourRow[]> = {}
  for (const s of STATIONS) {
    const others = STATIONS.filter((o) => o.id !== s.id)
    rows[s.id] = Array.from({ length: HOURS }, (_, t) => {
      // Virtual station: the other stations' level, rescaled to this station (never reads itself).
      const scaled = others.map((o) => raw[o.id][t] / o.factor)
      const sorted = [...scaled].sort((a, b) => a - b)
      const median = sorted[Math.floor(sorted.length / 2)]
      const virtual = median * s.factor
      const othersRaw = others.map((o) => raw[o.id][t])
      const v = raw[s.id][t]
      const ratio = Math.log((v + 1) / (virtual + 1))
      const detectors: Detector[] = []
      if (ratio < -1) detectors.push('drop')
      if (ratio > 1) detectors.push('jump')
      // Stuck: same value for ≥ 6 hours (this hour included) while the virtual station moves > 15.
      if (t >= 5) {
        const win = raw[s.id].slice(t - 5, t + 1)
        const vwin = rows[s.id]?.slice(t - 5, t).map((x) => x.virtual) ?? []
        const moves = [...vwin, virtual]
        if (win.every((x) => x === v) && Math.max(...moves) - Math.min(...moves) > 15) detectors.push('stuck')
      }
      const flagged = detectors.length > 0
      const used = flagged ? virtual : v
      const pRaw = alertProb(v)
      const pUsed = alertProb(used)
      const row: HourRow = {
        t,
        station: s.id,
        raw: v,
        virtual,
        othersMin: Math.min(...othersRaw),
        othersMax: Math.max(...othersRaw),
        flagged,
        detectors,
        used,
        pRaw,
        pUsed,
        severity: flagged ? severityOf(pRaw, pUsed) : null,
      }
      rows[s.id] = [...(rows[s.id] ?? []), row]
      return row
    })
  }

  // One notification when a run of consecutive flagged hours starts, with that hour's level;
  // a follow-up ("nâng mức") whenever a later hour of the run reaches a higher level.
  const order: Severity[] = ['watch', 'notable', 'critical']
  const notifications: Notification[] = []
  for (const s of STATIONS) {
    const list = rows[s.id]
    const name = s.name
    let t = 0
    while (t < HOURS) {
      if (!list[t].flagged) {
        t++
        continue
      }
      let end = t
      while (end + 1 < HOURS && list[end + 1].flagged) end++
      let level = -1
      for (let u = t; u <= end; u++) {
        const h = list[u]
        const sev = h.severity!
        if (order.indexOf(sev) <= level) continue
        const escalation = level >= 0
        level = order.indexOf(sev)
        const since = escalation ? ` (máy báo lỗi từ ${hourLabel(t)})` : ''
        const text =
          `${escalation ? 'Nâng mức. ' : ''}${name}, ${hourLabel(u)}${since}: số đo ${fmt(h.raw)} µg/m³, trạm ảo ước ${fmt(h.virtual)} µg/m³; ` +
          `3 trạm còn lại đo ${fmt(h.othersMin)}–${fmt(h.othersMax)}. ` +
          `Bộ phát hiện: ${h.detectors.map((d) => DETECTOR_LABEL[d]).join(', ')}. ` +
          `Khả năng cảnh báo giờ tới: ${pct(h.pRaw)} nếu tin số đo, ${pct(h.pUsed)} nếu dùng số ước lượng. ` +
          `Mức: ${SEVERITY_LABEL[sev]}. Việc nên làm: ${ACTION[sev]}.`
        notifications.push({
          id: `${s.id}-${u}`,
          station: s.id,
          t: u,
          tEnd: end,
          escalation,
          severity: sev,
          detectors: h.detectors,
          raw: h.raw,
          virtual: h.virtual,
          othersMin: h.othersMin,
          othersMax: h.othersMax,
          pRaw: h.pRaw,
          pUsed: h.pUsed,
          action: ACTION[sev],
          text,
        })
      }
      t = end + 1
    }
  }
  notifications.sort((a, b) => a.t - b.t || a.station.localeCompare(b.station))
  return { rows, notifications }
}

/** Did the guardian do what each built-in situation expects? */
export function scenarioOutcome(sk: Sketch, sc: Scenario) {
  const stations = sc.station === '*' ? STATIONS.map((s) => s.id) : [sc.station]
  const hits = stations.flatMap((id) => sk.rows[id].slice(sc.start, sc.end + 1).filter((x) => x.flagged))
  const flagged = hits.length > 0
  const firstHit = hits.length ? Math.min(...hits.map((x) => x.t)) : null
  const ok = sc.expect === 'flag' ? flagged : !flagged
  return { flagged, firstHit, ok, flaggedHours: hits.length }
}
