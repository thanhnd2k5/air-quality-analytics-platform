import { Box, Group, Text } from '@mantine/core'
import type { ECharts } from 'echarts'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import type { AlertV3Point } from '../api/alerts'
import { fmtNum } from '../format'
import { INK, NEUTRAL_SERIES, SERIES, STATUS } from '../theme'
import { count, fullHour, pct } from './AlertV3Utils'
import { Chart } from './Chart'
import { Dot } from './Pm25Badge'

// Per-hour outcome; TN stays a quiet grey so the errors (FP, FN) stand out.
const OUTCOME = {
  TP: { label: 'Cảnh báo đúng', color: STATUS.good },
  FP: { label: 'Báo nhầm', color: STATUS.warning },
  FN: { label: 'Bỏ sót', color: STATUS.critical },
  TN: { label: 'Đúng là sạch', color: INK.border },
} as const
type OutcomeCode = keyof typeof OUTCOME

const BAND = { color: SERIES.blue, opacity: 0.13 }

function hourLabel(iso: string) {
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)} ${iso.slice(11, 13)}h`
}

const right = (p: AlertV3Point) => p.pred_alert === p.y_alert

/** Up / down triangle, filled when the model was right at that switch hour, hollow when wrong. */
function SwitchGlyph({ hollow }: { hollow?: boolean }) {
  return (
    <svg width="22" height="10" viewBox="0 0 22 10" aria-hidden style={{ flex: 'none' }}>
      <path d="M1 9 L5 1 L9 9 Z" fill={hollow ? INK.surface : INK.primary} stroke={INK.primary} strokeWidth="1.2" />
      <path d="M13 1 L17 9 L21 1 Z" fill={hollow ? INK.surface : INK.primary} stroke={INK.primary} strokeWidth="1.2" />
    </svg>
  )
}

type Props = {
  points: AlertV3Point[]
  threshold: number
  stationName: string
  modelLabel: string
  height?: number
  /** Called with the hour under the pointer when the user clicks the PM2.5 plot. */
  onHourClick?: (point: AlertV3Point) => void
}

/**
 * One station, hour by hour (target hour = t + 1): observed PM2.5, a light band where the model
 * raised the alert, triangles on the hours where the state switched (▲ up, ▼ down; filled =
 * the model got that hour right) and a thin strip with each hour's outcome.
 */
export function AlertV3SwitchTimeline({ points, threshold, stationName, modelLabel, height = 340, onHourClick }: Props) {
  // The click listener is attached once per chart instance; it reads the latest props via refs.
  const clickRef = useRef(onHourClick)
  const pointsRef = useRef(points)
  useEffect(() => {
    clickRef.current = onHourClick
    pointsRef.current = points
  }, [onHourClick, points])
  const onReady = useCallback((chart: ECharts) => {
    chart.getZr().on('click', (e: { offsetX: number; offsetY: number }) => {
      const pixel = [e.offsetX, e.offsetY]
      if (!clickRef.current || !chart.containPixel({ gridIndex: 0 }, pixel)) return
      const [x] = chart.convertFromPixel({ gridIndex: 0 }, pixel) as number[]
      const p = pointsRef.current[Math.round(x)]
      if (p) clickRef.current(p)
    })
  }, [])

  const stats = useMemo(() => {
    const outcomes: Record<OutcomeCode, number> = { TP: 0, FP: 0, FN: 0, TN: 0 }
    let switches = 0
    let caught = 0
    for (const p of points) {
      if (p.outcome in outcomes) outcomes[p.outcome as OutcomeCode] += 1
      if (p.switch_direction !== 'stay') {
        switches += 1
        if (right(p)) caught += 1
      }
    }
    return { outcomes, switches, caught }
  }, [points])

  const option = useMemo(() => {
    const s = points
    const x = s.map((p) => hourLabel(p.target_time))
    const peak = Math.max(threshold, ...s.map((p) => p.pm25_target ?? 0))
    const yMax = Math.ceil((peak * 1.1) / 50) * 50
    const tooltipFor = (params: { dataIndex: number }[]) => {
      const p = s[params[0]?.dataIndex ?? -1]
      if (!p) return ''
      const o = OUTCOME[p.outcome as OutcomeCode]
      const sw =
        p.switch_direction === 'up'
          ? `<b>Giờ đổi trạng thái: lên</b> (${right(p) ? 'mô hình đoán đúng' : 'mô hình đoán sai'})`
          : p.switch_direction === 'down'
            ? `<b>Giờ đổi trạng thái: xuống</b> (${right(p) ? 'mô hình đoán đúng' : 'mô hình đoán sai'})`
            : ''
      return [
        `<b>${fullHour(p.target_time)}</b>`,
        `PM2.5: <b>${p.pm25_target == null ? '—' : `${fmtNum(p.pm25_target, 0)} µg/m³`}</b> (giờ trước ${p.pm25_at_origin == null ? '—' : fmtNum(p.pm25_at_origin, 0)})`,
        p.p_alert == null
          ? ''
          : `Khả năng ≥ ${fmtNum(threshold, 0)}: ${pct(p.p_alert, 0)}${p.alert_cut == null ? '' : ` · ngưỡng giờ này ${pct(p.alert_cut, 0)}`} → <b>${p.pred_alert ? 'báo' : 'không báo'}</b>`,
        o ? `<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${o.color};margin-right:6px"></span>${o.label}` : '',
        sw,
      ]
        .filter(Boolean)
        .join('<br/>')
    }
    const marks = s
      .map((p, i) => ({ p, i }))
      .filter(({ p }) => p.switch_direction !== 'stay' && p.pm25_target != null)
      .map(({ p, i }) => ({
        value: [i, p.pm25_target],
        symbolRotate: p.switch_direction === 'down' ? 180 : 0,
        itemStyle: right(p)
          ? { color: INK.primary, borderColor: INK.surface, borderWidth: 1.5 }
          : { color: INK.surface, borderColor: INK.primary, borderWidth: 1.5 },
      }))
    return {
      tooltip: { trigger: 'axis', formatter: tooltipFor },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      // Fixed left edge (no containLabel) so the plot and the strip share the same x positions.
      grid: [
        { left: 52, right: 16, top: 28, bottom: 64 },
        { left: 52, right: 16, height: 12, bottom: 30 },
      ],
      xAxis: [
        { type: 'category', data: x, gridIndex: 0, axisLabel: { show: false } },
        { type: 'category', data: x, gridIndex: 1, axisLine: { show: false } },
      ],
      yAxis: [
        { type: 'value', name: 'PM2.5 (µg/m³)', gridIndex: 0, min: 0, max: yMax },
        { type: 'value', gridIndex: 1, min: 0, max: 1, show: false },
      ],
      graphic: [{ type: 'text', left: 0, bottom: 30, style: { text: 'Kết quả', fill: INK.muted, fontSize: 11 } }],
      series: [
        {
          name: 'Mô hình báo',
          type: 'bar',
          data: s.map((p) => (p.pred_alert === 1 ? yMax : null)),
          barWidth: '100%',
          itemStyle: { color: BAND.color, opacity: BAND.opacity, borderRadius: 0 },
          emphasis: { disabled: true },
          silent: true,
          z: 1,
        },
        {
          name: 'PM2.5',
          type: 'line',
          data: s.map((p) => p.pm25_target),
          showSymbol: false,
          color: NEUTRAL_SERIES.strong,
          z: 3,
          markLine: {
            symbol: 'none',
            silent: true,
            label: { formatter: `${fmtNum(threshold, 0)} µg/m³`, position: 'insideEndTop', color: INK.secondary, fontSize: 11 },
            lineStyle: { color: INK.secondary, type: 'dashed', width: 1 },
            data: [{ yAxis: threshold }],
          },
        },
        {
          name: 'Giờ đổi trạng thái',
          type: 'scatter',
          symbol: 'triangle',
          symbolSize: 12,
          z: 5,
          data: marks,
        },
        {
          name: 'Kết quả',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          barWidth: '100%',
          emphasis: { disabled: true },
          silent: true,
          data: s.map((p) => ({
            value: 1,
            itemStyle: { color: OUTCOME[p.outcome as OutcomeCode]?.color ?? INK.border, borderRadius: 0 },
          })),
        },
      ],
    }
  }, [points, threshold])

  const o = stats.outcomes
  return (
    <>
      <Chart
        option={option}
        height={height}
        onReady={onHourClick ? onReady : undefined}
        label={`PM2.5 theo giờ tại ${stationName}, ${modelLabel}: ${stats.switches} giờ đổi trạng thái, đoán đúng ${stats.caught}; ${o.TP} cảnh báo đúng, ${o.FP} báo nhầm, ${o.FN} bỏ sót.`}
      />
      <Group gap="lg" mt="xs" wrap="wrap">
        <Group gap={6} wrap="nowrap">
          <Box
            w={14}
            h={10}
            style={{ borderRadius: 2, background: `color-mix(in srgb, ${BAND.color} 30%, white)`, flex: 'none' }}
            aria-hidden
          />
          <Text size="xs">Mô hình báo ≥ {fmtNum(threshold, 0)}</Text>
        </Group>
        <Group gap={6} wrap="nowrap">
          <SwitchGlyph />
          <Text size="xs">
            Giờ đổi trạng thái:{' '}
            <Text span inherit fw={650} className="tabular">
              đúng {count(stats.caught)}/{count(stats.switches)}
            </Text>
          </Text>
          <SwitchGlyph hollow />
          <Text size="xs" c="dimmed">
            rỗng = đoán sai
          </Text>
        </Group>
        {(Object.keys(OUTCOME) as OutcomeCode[]).map((code) => (
          <Group key={code} gap={6} wrap="nowrap">
            <Dot color={OUTCOME[code].color} size={10} />
            <Text size="xs">
              {OUTCOME[code].label}{' '}
              <Text span inherit fw={650} className="tabular">
                {count(o[code])}
              </Text>
            </Text>
          </Group>
        ))}
      </Group>
    </>
  )
}
