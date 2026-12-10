import { useMemo } from 'react'
import { fmtAxis, fmtSigned } from '../format'
import { INK, NEUTRAL_SERIES, SERIES } from '../theme'
import { Chart } from './Chart'
import { boxKey, polLabel, signedPct, UNIT } from './PolicyShared'

export type ScoreItem = {
  pollutant: string
  obsPct: number
  normPct: number
  /** Vu et al. (2019), whole city */
  paperPct: number | null
  /** Theil-Sen slope of the weather-removed series, per year (city only) */
  slope: number | null
}

/** Rounded at the data end, square at the zero line (bars below 0 end at the bottom). */
function radius(v: number | null) {
  return v != null && v < 0 ? [0, 0, 4, 4] : [4, 4, 0, 0]
}

/** % change first → last year for every pollutant: measured, weather removed, and the paper. */
export function PolicyScorecardChart({
  items,
  selected,
  paperName,
  height = 340,
}: {
  items: ScoreItem[]
  selected: string
  paperName: string
  height?: number
}) {
  const option = useMemo(() => {
    const bars = [
      { name: 'Số đo', color: NEUTRAL_SERIES.soft, value: (i: ScoreItem) => i.obsPct },
      { name: 'Đã trừ thời tiết', color: SERIES.blue, value: (i: ScoreItem) => i.normPct },
      { name: paperName, color: SERIES.orange, value: (i: ScoreItem) => i.paperPct },
    ]
    const sel = polLabel(selected)
    const tooltip = (params: { dataIndex: number }[]) => {
      const it = items[params[0]?.dataIndex ?? -1]
      if (!it) return ''
      return [
        `<b>${polLabel(it.pollutant)}</b>`,
        ...bars.map((b) => `${boxKey(b.color)}<b>${signedPct(b.value(it), b.color === SERIES.orange ? 0 : 1)}</b> ${b.name}`),
        it.slope != null
          ? `<span style="color:${INK.muted}">Đã trừ thời tiết, mỗi năm khoảng ${fmtSigned(it.slope, 1)} ${UNIT}</span>`
          : '',
      ]
        .filter(Boolean)
        .join('<br/>')
    }
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: tooltip },
      legend: { type: 'plain', data: bars.map((b) => b.name) },
      grid: { left: 8, right: 16, top: 48, bottom: 4, containLabel: true },
      xAxis: {
        type: 'category',
        data: items.map((i) => polLabel(i.pollutant)),
        axisLine: { onZero: false },
        // Each pollutant's weather-removed change sits under its name (the series the page is about).
        axisLabel: {
          interval: 0,
          formatter: (v: string, i: number) => {
            const it = items[i]
            const s = v === sel ? 'Sel' : ''
            return it ? `{name${s}|${v}}\n{val${s}|${signedPct(it.normPct)}}` : v
          },
          rich: {
            name: { color: INK.muted, fontSize: 11, lineHeight: 16 },
            nameSel: { color: INK.primary, fontSize: 12, fontWeight: 700, lineHeight: 16 },
            val: { color: INK.secondary, fontSize: 12, fontWeight: 600, lineHeight: 18 },
            valSel: { color: INK.primary, fontSize: 12, fontWeight: 700, lineHeight: 18 },
          },
        },
      },
      yAxis: { type: 'value', name: '% thay đổi', axisLabel: { formatter: (v: number) => `${fmtAxis(v)}%` } },
      series: bars.map((b) => ({
        name: b.name,
        type: 'bar',
        barMaxWidth: 24,
        barGap: '10%',
        itemStyle: { color: b.color },
        data: items.map((it) => {
          const v = b.value(it)
          return {
            value: v == null ? null : Number(v.toFixed(1)),
            itemStyle: { borderRadius: radius(v) },
          }
        }),
        markLine:
          b.color === SERIES.blue
            ? { symbol: 'none', silent: true, label: { show: false }, lineStyle: { color: INK.axis, type: 'solid', width: 1 }, data: [{ yAxis: 0 }] }
            : undefined,
      })),
    }
  }, [items, selected, paperName])

  return (
    <Chart
      option={option}
      height={height}
      label="Phần trăm thay đổi của 6 chất ô nhiễm: số đo, đã trừ thời tiết và số của bài báo Vu et al. 2019."
    />
  )
}
