// The next 24 hours for one station as one chart: the PM2.5 measured over the last 24 hours, a
// "Bây giờ" line, then one block per horizon (+3 … +24) spanning the predicted level's µg/m³ band.
// The level bands sit faintly behind everything and are labelled on the right (they are the legend).
import { Box, Text, UnstyledButton } from '@mantine/core'
import type { ECharts } from 'echarts'
import { useEffect, useMemo, useRef } from 'react'
import type { AlertV3Next24, Next24Cell } from '../api/alerts'
import { fmtNum } from '../format'
import { INK, NEUTRAL_SERIES } from '../theme'
import { msOf, pct } from './AlertV3Utils'
import { LEVEL_COLORS, LEVEL_EDGES, LEVEL_NAMES, LEVEL_RANGES } from './AlertV3Levels'
import { Chart } from './Chart'

const HOUR = 3600_000
const GRID = { left: 44, right: 76, top: 28, bottom: 30 }
// Text on the level fill: dark on the light fills (Vàng, Cam), white on the dark ones.
const ON_LEVEL = ['#ffffff', INK.primary, INK.primary, '#ffffff']

const hh = (ms: number) => `${String(new Date(ms).getUTCHours()).padStart(2, '0')}:00`
const ddmm = (ms: number) => {
  const d = new Date(ms)
  return `${String(d.getUTCDate()).padStart(2, '0')}/${String(d.getUTCMonth() + 1).padStart(2, '0')}`
}

export type Observed = { t: number; v: number }[]

type Props = {
  data: AlertV3Next24
  /** Hourly PM2.5 measured around the origin (ms → µg/m³), from the existing timeline endpoint. */
  observed: Observed
  /** Draw the PM2.5 measured after the origin (thin dashed), to check the forecast. */
  review: boolean
  selected: number | null
  onPick: (horizon: number) => void
}

function blockTip(c: Next24Cell, review: boolean) {
  const t = msOf(c.target_time ?? '')
  const lv = c.pred_level as number
  const p = c.p_level
  const lines = [
    `<b>${hh(t)} ${ddmm(t)}</b> (+${c.horizon_h} giờ)`,
    `Báo <b>${LEVEL_NAMES[lv]}</b>${p ? `, khả năng ${pct(p[lv], 0)}` : ''}`,
  ]
  if (p) lines.push(p.map((v, k) => `${LEVEL_NAMES[k]} ${pct(v, 0)}`).join(' · '))
  if (review)
    lines.push(c.y_level_vi != null ? `Thực tế: ${c.y_level_vi} (${fmtNum(c.pm25_target, 0)} µg/m³)` : 'Chưa có số đo thực tế')
  lines.push(c.has_explanation ? '<i>Bấm để xem vì sao</i>' : '<i>Giờ này không có giải thích tính sẵn</i>')
  return lines.join('<br/>')
}

export function AlertV3Next24Chart({ data, observed, review, selected, onPick }: Props) {
  const origin = msOf(data.origin_time)
  const cells = useMemo(() => data.cells.filter((c) => c.available && c.pred_level != null && c.target_time), [data])
  const xMin = origin - 24 * HOUR
  const xMax = origin + 25.5 * HOUR
  const frac = (t: number) => (t - xMin) / (xMax - xMin)

  const pickRef = useRef(onPick)
  useEffect(() => {
    pickRef.current = onPick
  }, [onPick])

  const option = useMemo(() => {
    const past = observed.filter((p) => p.t >= xMin && p.t <= origin).map((p) => [p.t, p.v])
    const after = review ? observed.filter((p) => p.t >= origin && p.t <= origin + 24 * HOUR).map((p) => [p.t, p.v]) : []
    const top = Math.max(150, ...past.map((p) => p[1]), ...after.map((p) => p[1]))
    const yMax = Math.ceil((top + 10) / 50) * 50
    const edges = [...LEVEL_EDGES, yMax]
    const bands = LEVEL_NAMES.map((name, k) => [
      {
        yAxis: edges[k],
        name: `${name}\n${LEVEL_RANGES[k]}`,
        itemStyle: { color: LEVEL_COLORS[k], opacity: 0.09 },
        label: { color: INK.secondary },
      },
      { yAxis: edges[k + 1] },
    ])
    const blocks = cells.map((c) => {
      const t = msOf(c.target_time as string)
      const lv = c.pred_level as number
      return {
        value: [t - 1.5 * HOUR, t + 1.5 * HOUR, edges[lv], edges[lv + 1], c.horizon_h, lv, c.p_level?.[lv] ?? 1],
        cell: c,
      }
    })
    return {
      grid: GRID,
      tooltip: {
        trigger: 'item',
        formatter: (p: { seriesName: string; data: { cell?: Next24Cell } | number[] }) => {
          if (p.seriesName === 'Dự báo' && !Array.isArray(p.data) && p.data.cell) return blockTip(p.data.cell, review)
          if (Array.isArray(p.data)) {
            const [t, v] = p.data
            return `${hh(t)} ${ddmm(t)}<br/>${p.seriesName}: <b>${fmtNum(v, 0)}</b> µg/m³`
          }
          return ''
        },
      },
      xAxis: {
        type: 'value',
        min: xMin,
        max: xMax,
        interval: 6 * HOUR,
        splitLine: { show: false },
        axisLine: { show: true, lineStyle: { color: INK.axis } },
        // The forecast part gets its own hour buttons under the chart; label only the measured part.
        axisLabel: {
          color: INK.muted,
          fontSize: 11,
          formatter: (v: number) => (v > origin ? '' : new Date(v).getUTCHours() === 0 ? `${hh(v)}\n${ddmm(v)}` : hh(v)),
        },
      },
      yAxis: {
        type: 'value',
        min: 0,
        max: yMax,
        interval: 50,
        name: 'µg/m³',
        splitLine: { show: false },
      },
      series: [
        {
          name: 'Đã đo',
          type: 'line',
          data: past,
          showSymbol: false,
          symbolSize: 5,
          lineStyle: { width: 2, color: NEUTRAL_SERIES.strong },
          itemStyle: { color: NEUTRAL_SERIES.strong },
          z: 4,
          markArea: { silent: true, data: bands, label: { position: 'right', fontSize: 11, lineHeight: 14 } },
          markLine: {
            symbol: 'none',
            silent: true,
            data: [
              {
                xAxis: origin,
                lineStyle: { color: INK.primary, type: 'solid', width: 1 },
                label: { formatter: 'Bây giờ', position: 'end', color: INK.primary, fontSize: 11, fontWeight: 600 },
              },
            ],
          },
        },
        {
          name: 'Dự báo',
          type: 'custom',
          data: blocks,
          encode: { x: [0, 1], y: [2, 3] },
          z: 2,
          renderItem: (
            _: unknown,
            api: { value: (i: number) => number; coord: (v: number[]) => number[] },
          ) => {
            const [x0, y1] = api.coord([api.value(0), api.value(3)])
            const [x1, y0] = api.coord([api.value(1), api.value(2)])
            const lv = api.value(5)
            const p = api.value(6)
            const sel = api.value(4) === selected
            const w = x1 - x0 - 4
            const h = y0 - y1
            return {
              type: 'group',
              children: [
                {
                  type: 'rect',
                  shape: { x: x0 + 2, y: y1, width: w, height: h, r: 6 },
                  style: {
                    fill: LEVEL_COLORS[lv],
                    opacity: 0.35 + 0.65 * p,
                    stroke: sel ? INK.primary : 'transparent',
                    lineWidth: 2,
                  },
                },
                {
                  type: 'text',
                  silent: true,
                  style: {
                    text: LEVEL_NAMES[lv],
                    x: x0 + 2 + w / 2,
                    y: y1 + Math.min(h / 2, 28),
                    align: 'center',
                    verticalAlign: 'middle',
                    fill: p >= 0.5 ? ON_LEVEL[lv] : INK.primary,
                    font: `600 12px Inter, "Segoe UI", system-ui, sans-serif`,
                  },
                },
              ],
            }
          },
        },
        {
          name: 'Thực tế sau đó',
          type: 'line',
          data: after,
          showSymbol: false,
          symbolSize: 5,
          lineStyle: { width: 1.5, type: [4, 3], color: INK.primary },
          itemStyle: { color: INK.primary },
          z: 5,
        },
      ],
    }
  }, [cells, observed, review, selected, origin, xMin, xMax])

  const label = `PM2.5 ở ${data.station_name ?? ''}: đã đo 24 giờ qua và mức dự báo cho 24 giờ tới`

  return (
    <Box>
      <Chart
        option={option}
        height={300}
        label={label}
        onReady={(chart: ECharts) =>
          chart.on('click', (p) => {
            if (p.seriesName === 'Dự báo' && Array.isArray(p.value)) pickRef.current(Number(p.value[4]))
          })
        }
      />
      {/* The forecast hours: one button per block, under it, for keyboard use and as the axis labels. */}
      <Box pos="relative" h={20} mt={-26}>
        {cells.map((c) => {
          const t = msOf(c.target_time as string)
          const lv = c.pred_level as number
          const isSel = selected === c.horizon_h
          return (
            <UnstyledButton
              key={c.horizon_h}
              onClick={() => onPick(c.horizon_h)}
              aria-pressed={isSel}
              aria-label={`+${c.horizon_h} giờ, ${hh(t)} ${ddmm(t)}: ${LEVEL_NAMES[lv]}${
                c.p_level ? `, khả năng ${pct(c.p_level[lv], 0)}` : ''
              }. Xem vì sao.`}
              style={{
                position: 'absolute',
                left: `calc(${GRID.left}px + (100% - ${GRID.left + GRID.right}px) * ${frac(t)})`,
                transform: 'translateX(-50%)',
                borderRadius: 4,
                padding: '0 3px',
              }}
            >
              <Text fz={11} c={isSel ? INK.primary : INK.muted} fw={isSel ? 700 : 400} className="tabular">
                {hh(t)}
              </Text>
            </UnstyledButton>
          )
        })}
      </Box>
    </Box>
  )
}
