import { apiGet } from './client'

export type ConfusionMatrix = {
  tp: number
  fp: number
  fn: number
  tn: number
  accuracy: number | null
  precision: number | null
  recall: number | null
  f1: number | null
  onsets: number
  onsets_detected: number
}

export type StationAlertMetrics = {
  station_key: number
  station_name: string
  positives: number
  f1_model: number | null
  f1_persistence: number | null
  recall_model: number | null
  recall_persistence: number | null
}

export type AlertSummary = {
  split: string
  model_version: string | null
  alert_threshold: number | null
  probability_cutoff: number | null
  n: number
  model: ConfusionMatrix
  persistence: ConfusionMatrix
  stations: StationAlertMetrics[]
}

export type AlertMeta = {
  data_min: string
  data_max: string
  default_from: string
  default_to: string
}

export type AlertPoint = {
  target_time: string
  actual_pm25: number | null
  predicted_proba: number | null
  actual_alert: number
  predicted_alert: number
  persistence_alert: number
  outcome: string
}

export type AlertTimeline = {
  station_key: number
  date_from: string
  date_to: string
  probability_cutoff: number | null
  alert_threshold: number | null
  series: AlertPoint[]
}

export function fetchAlertMeta() {
  return apiGet<AlertMeta>('/api/alerts/meta')
}

export function fetchAlertSummary(split = 'test') {
  return apiGet<AlertSummary>(`/api/alerts/summary?split=${split}`)
}

export function fetchAlertTimeline(opts: { station_key: number; date_from?: string; date_to?: string }) {
  const sp = new URLSearchParams()
  sp.set('station_key', String(opts.station_key))
  if (opts.date_from) sp.set('date_from', opts.date_from)
  if (opts.date_to) sp.set('date_to', opts.date_to)
  return apiGet<AlertTimeline>(`/api/alerts/timeline?${sp.toString()}`)
}

// ---------------------------------------------------------------------------
// v3 alerts: H2 state-switch model (1 h) and H3 four-level alerts (+3 … +24 h, every 3 h)
// ---------------------------------------------------------------------------
/** The whole-day strip: one direct model per horizon. */
export const STRIP_HORIZONS = [3, 6, 9, 12, 15, 18, 21, 24] as const
export type StripHorizon = (typeof STRIP_HORIZONS)[number]
export type AlertV3Horizon = 1 | StripHorizon
export type AlertV3Model = 'v1_locked' | 'v3_flip' | 'v3_horizons'

export type SwitchAccuracy = { n: number; correct: number; accuracy: number | null }

export type SwitchBreakdown = {
  up: SwitchAccuracy
  down: SwitchAccuracy
  all: SwitchAccuracy
  stay: SwitchAccuracy
}

export type LevelScores = {
  level_names: string[]
  /** Rows = actual level, columns = predicted level (0 Xanh … 3 Đỏ). */
  confusion: number[][]
  accuracy: number | null
  macro_f1: number | null
  kappa_qw: number | null
  f1_per_level: number[]
  f1_red: number | null
  precision_red: number | null
  recall_red: number | null
  brier_red: number | null
}

export type AlertV3Side = {
  label: string
  binary: ConfusionMatrix
  switch: SwitchBreakdown
  levels: LevelScores | null
}

export type AlertV3Summary = {
  horizon_h: number
  model_version: AlertV3Model
  model_family: string | null
  model_label: string
  split: string
  n: number
  alert_threshold: number
  alert_cut: number | null
  tau_up: number | null
  tau_down: number | null
  persistence_cut: number | null
  model: AlertV3Side
  persistence: AlertV3Side
  stations: StationAlertMetrics[]
  notes: string[]
  /** Metric → 95% day-block bootstrap CI of the gain (test split; {} when no artifact covers it). */
  delta_ci?: Record<string, AlertV3DeltaCI>
}

export type AlertV3DeltaCI = {
  versus: string
  delta: number
  ci_lo: number
  ci_hi: number
}

export type AlertV3Point = {
  origin_time: string
  target_time: string
  pm25_at_origin: number | null
  pm25_target: number | null
  current_level: number
  y_level: number | null
  pred_level: number | null
  p_level: number[] | null
  p_alert: number | null
  alert_cut: number | null
  y_alert: number
  pred_alert: number
  outcome: string
  persistence_alert: number
  persistence_outcome: string
  switch_direction: 'up' | 'down' | 'stay'
  has_explanation: boolean
}

export type AlertV3Timeline = {
  station_key: number
  station_name: string | null
  horizon_h: number
  model_version: AlertV3Model
  model_label: string
  date_from: string
  date_to: string
  data_min: string
  data_max: string
  alert_threshold: number
  persistence_cut: number | null
  explained_hours: number
  series: AlertV3Point[]
}

export type AlertV3ExplainGroup = {
  group_code: string
  group_vi: string
  rank: number
  contribution_pp: number
  p_target_if_typical: number
  sentence_vi: string
}

export type AlertV3Explanation = {
  available: boolean
  message: string | null
  station_key: number
  station_name: string | null
  origin_time: string
  target_time: string | null
  horizon_h: number
  model_version: string | null
  pm25_at_origin: number | null
  pm25_target: number | null
  y_level_vi: string | null
  pred_level: number | null
  pred_level_vi: string | null
  p_red: number | null
  p_ge_cam: number | null
  target: string | null
  target_label_vi: string | null
  p_target: number | null
  summary_vi: string | null
  groups: AlertV3ExplainGroup[]
}

export type HorizonCurvePoint = {
  horizon_h: number
  /** "causal" = (A) không trạm gác, "causal_sentinel" = (A) có trạm gác, "perfect_prog" = giả định. */
  mode: string
  mode_label_vi: string
  line_label_vi: string
  /** perfect-prog: real weather at t+h plus noise — "giả định", not a real result. */
  assumed: boolean
  model: string
  model_label_vi: string
  model_test_f1: number | null
  best_baseline: string
  best_baseline_label_vi: string
  best_baseline_cut: number | null
  best_baseline_test_f1: number | null
  gap: number | null
  gap_ci_lo: number | null
  gap_ci_hi: number | null
  gap_positive: boolean
}

export type HorizonCurveLine = {
  mode: string
  label_vi: string
  assumed: boolean
  /** The line of the feature set the 24-hour strip uses. */
  product: boolean
  gap_end_horizon: number | null
}

export type AlertV3HorizonCurve = {
  metric: string
  /** Stop horizon of the product line. */
  gap_end_horizon: number | null
  gap_end_horizon_assumed: number | null
  gap_end_sentence_vi: string
  product_mode: string
  rule_vi: string
  horizons: number[]
  lines: HorizonCurveLine[]
  points: HorizonCurvePoint[]
  notes: string[]
}

export function fetchAlertV3Summary(horizon: AlertV3Horizon, model?: AlertV3Model) {
  const sp = new URLSearchParams({ horizon: String(horizon) })
  if (model) sp.set('model', model)
  return apiGet<AlertV3Summary>(`/api/alerts/v3/summary?${sp.toString()}`)
}

export function fetchAlertV3Timeline(opts: {
  station: number
  horizon: AlertV3Horizon
  model?: AlertV3Model
  start?: string
  end?: string
}) {
  const sp = new URLSearchParams({ station: String(opts.station), horizon: String(opts.horizon) })
  if (opts.model) sp.set('model', opts.model)
  if (opts.start) sp.set('start', opts.start)
  if (opts.end) sp.set('end', opts.end)
  return apiGet<AlertV3Timeline>(`/api/alerts/v3/timeline?${sp.toString()}`)
}

/**
 * Per-hour explanation. The API answers 404 with a Vietnamese `detail` when the hour has no
 * precomputed explanation (not Cam/Đỏ, not in test, or horizon 1 h); that comes back here as
 * `{ available: false, message }` instead of an error.
 */
export async function fetchAlertV3Explanation(opts: {
  station: number
  originTime: string
  horizon: AlertV3Horizon
}): Promise<AlertV3Explanation | { available: false; message: string }> {
  const sp = new URLSearchParams({
    station: String(opts.station),
    time: opts.originTime.slice(0, 16),
    horizon: String(opts.horizon),
  })
  try {
    return await apiGet<AlertV3Explanation>(`/api/alerts/v3/explain?${sp.toString()}`)
  } catch (err) {
    const text = err instanceof Error ? err.message : String(err)
    if (text.startsWith('404')) return { available: false, message: text.replace(/^404[^:]*:\s*/, '') }
    throw err
  }
}

const CURVE_LABEL_VI: Record<string, string> = {
  causal: '(A) không trạm gác',
  causal_sentinel: '(A) có trạm gác',
  perfect_prog: 'Giả định: biết trước thời tiết thật lúc t+h',
}

/** Older API builds send no `lines` / `product_mode`: derive them from the points. */
function withLines(curve: AlertV3HorizonCurve): AlertV3HorizonCurve {
  if (curve.lines && curve.product_mode) return curve
  const product = 'causal'
  const modes = [...new Set(curve.points.map((p) => p.mode))]
  return {
    ...curve,
    product_mode: product,
    points: curve.points.map((p) => ({ ...p, line_label_vi: p.line_label_vi ?? CURVE_LABEL_VI[p.mode] ?? p.mode })),
    lines: modes.map((mode) => ({
      mode,
      label_vi: CURVE_LABEL_VI[mode] ?? mode,
      assumed: mode === 'perfect_prog',
      product: mode === product,
      gap_end_horizon: mode === product ? curve.gap_end_horizon : null,
    })),
  }
}

export function fetchAlertV3HorizonCurve() {
  return apiGet<AlertV3HorizonCurve>('/api/alerts/v3/horizon-curve').then(withLines)
}

// ---------------------------------------------------------------------------
// The next 24 hours for one station (+3 … +24) and the per-horizon scores
// ---------------------------------------------------------------------------
export type Next24Cell = {
  horizon_h: number
  available: boolean
  target_time?: string | null
  pred_level?: number | null
  pred_level_vi?: string | null
  /** Raw per-horizon model level (what the explanations describe). */
  pred_level_raw?: number | null
  p_level?: number[] | null
  y_level?: number | null
  y_level_vi?: string | null
  pm25_target?: number | null
  has_explanation: boolean
}

export type AlertV3Next24 = {
  station_key: number
  station_name: string | null
  origin_time: string
  origin_is_default: boolean
  default_rule_vi: string
  split: string | null
  pm25_at_origin: number | null
  current_level: number | null
  current_level_vi: string | null
  display_variant: 'raw' | 'smoothed'
  data_min: string
  data_max: string
  cells: Next24Cell[]
}

export type HorizonScore = {
  horizon_h: number
  model_family: string | null
  model_label: string
  n: number
  model: LevelScores
  persistence: LevelScores
  n_change: number
  share_change: number | null
  acc_change_model: number | null
  acc_change_persistence: number | null
  acc_stay_model: number | null
  acc_stay_persistence: number | null
  delta_ci?: Record<string, AlertV3DeltaCI>
}

export type AlertV3Horizons = {
  split: string
  display_variant: 'raw' | 'smoothed'
  smoothing_rule_vi: string
  val_macro_f1_mean: Record<string, number>
  /** Feature set of the strip, chosen on validation: "sentinel" adds "Trạm gác ngoài Bắc Kinh". */
  feature_set: 'base' | 'sentinel'
  feature_set_val_macro_f1_mean: Record<string, number>
  /** Validation check: sentinel data read k hours early → share of the gain left (key = k). */
  sentinel_lag_horizon_h?: number | null
  sentinel_lag_gain_share?: Record<string, number>
  horizons: HorizonScore[]
}

/** One station, one origin hour (omit `origin` for the default hour chosen by the API's fixed rule). */
export function fetchAlertV3Next24(opts: { station: number; origin?: string }) {
  const sp = new URLSearchParams({ station: String(opts.station) })
  if (opts.origin) sp.set('origin', opts.origin.slice(0, 16))
  return apiGet<AlertV3Next24>(`/api/alerts/v3/next24?${sp.toString()}`)
}

export function fetchAlertV3Horizons() {
  return apiGet<AlertV3Horizons>('/api/alerts/v3/horizons')
}
