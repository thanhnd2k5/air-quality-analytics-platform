import { useMemo } from 'react'
import type { MonthlyTrendPoint } from '../api/policy'
import { fmtNum, fmtSigned } from '../format'
import { INK, NEUTRAL_SERIES, SERIES } from '../theme'
import { Chart } from './Chart'
import { lineKey, polDigits, polLabel, UNIT } from './PolicyShared'

const LINES = [
  { name: 'Số đo', key: 'observed', color: NEUTRAL_SERIES.soft, width: 1.5 },
  { name: 'Đã trừ thời tiết', key: 'norm_seasonal', color: SERIES.blue, width: 2 },
  { name: 'Xu hướng (bỏ cả nhịp mùa)', key: 'norm_full', color: NEUTRAL_SERIES.strong, width: 2 },
] as const

/** Monthly means: measured, with the weather removed, and the trend with the season removed too. */
export function PolicyMonthlyChart({
  monthly,
  pollutant,
  scope,
  height = 340,
}: {
  monthly: MonthlyTrendPoint[]
  pollutant: string
  scope: string
  height?: number
}) {
  const option = useMemo(() => {
    const d = polDigits(pollutant)
    const tooltip = (params: { dataIndex: number }[]) => {
      const p = monthly[params[0]?.dataIndex ?? -1]
      if (!p) return ''
      return [
        `<b>Tháng ${String(p.month).padStart(2, '0')}/${p.year}</b>`,
        ...LINES.map((l) => `${lineKey(l.color)}<b>${fmtNum(p[l.key], d)}</b> ${l.name}`),
        `<span style="color:${INK.muted}">Phần do thời tiết: ${fmtSigned(p.met_anomaly, d)} ${UNIT}</span>`,
      ].join('<br/>')
    }
    return {
      tooltip: { trigger: 'axis', formatter: tooltip },
      legend: { type: 'plain', data: LINES.map((l) => l.name) },
      grid: { left: 8, right: 16, top: 44, bottom: 4, containLabel: true },
      xAxis: {
        type: 'category',
        data: monthly.map((m) => m.label),
        boundaryGap: false,
        // One tick per year, on January.
        axisLabel: { interval: 0, formatter: (v: string) => (v.endsWith('-01') ? v.slice(0, 4) : '') },
      },
      yAxis: { type: 'value', name: UNIT },
      series: LINES.map((l, i) => ({
        name: l.name,
        type: 'line',
        data: monthly.map((m) => m[l.key]),
        showSymbol: false,
        z: i + 2,
        lineStyle: { color: l.color, width: l.width },
        itemStyle: { color: l.color },
      })),
    }
  }, [monthly, pollutant])

  return (
    <Chart
      option={option}
      height={height}
      label={`${polLabel(pollutant)} trung bình hằng tháng, ${scope}: số đo, đã trừ thời tiết và xu hướng.`}
    />
  )
}
