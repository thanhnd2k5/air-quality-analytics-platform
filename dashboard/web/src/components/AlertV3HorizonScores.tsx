import { Table } from '@mantine/core'
import { useMemo } from 'react'
import type { AlertV3Horizons, HorizonScore } from '../api/alerts'
import { fmtSigned } from '../format'
import { INK, NEUTRAL_SERIES, SERIES } from '../theme'
import { pct, toneOfCI } from './AlertV3Utils'
import { Chart } from './Chart'

const MODEL = 'Mô hình'
const PERSIST = 'Persistence (giữ mức hiện tại)'
const BAND = 'KTC 95% của phần hơn persistence'

const pts = (v: number | null | undefined) => (v == null ? null : v * 100)

function verdict(s: HorizonScore) {
  const t = toneOfCI(s.delta_ci?.macro_f1, true, 'same')
  return t === 'unsure' ? 'chưa chắc khác' : t === 'better' ? 'hơn chắc chắn' : t === 'worse' ? 'kém hơn' : ''
}

/**
 * Macro-F1 of the model and of persistence at every horizon. The band is persistence + the 95%
 * day-block bootstrap interval of (model − persistence): where it touches the persistence line,
 * the gain is not sure.
 */
export function AlertV3HorizonScoreChart({ data, height = 300 }: { data: AlertV3Horizons; height?: number }) {
  const option = useMemo(() => {
    const hs = data.horizons
    const lo = hs.map((s) => {
      const ci = s.delta_ci?.macro_f1
      return ci && s.persistence.macro_f1 != null ? (s.persistence.macro_f1 + ci.ci_lo) * 100 : null
    })
    const width = hs.map((s) => {
      const ci = s.delta_ci?.macro_f1
      return ci ? (ci.ci_hi - ci.ci_lo) * 100 : null
    })
    return {
      tooltip: {
        trigger: 'axis',
        formatter: (params: { dataIndex: number }[]) => {
          const s = hs[params[0]?.dataIndex ?? -1]
          if (!s) return ''
          const ci = s.delta_ci?.macro_f1
          const gain = ((s.model.macro_f1 ?? 0) - (s.persistence.macro_f1 ?? 0)) * 100
          return [
            `<b>Báo trước ${s.horizon_h} giờ</b> · ${s.model_label}`,
            `Mô hình: macro-F1 <b>${pct(s.model.macro_f1)}</b>`,
            `Persistence: ${pct(s.persistence.macro_f1)}`,
            `Chênh <b>${fmtSigned(gain)} điểm</b>${
              ci ? ` (KTC 95%: ${fmtSigned(ci.ci_lo * 100)} … ${fmtSigned(ci.ci_hi * 100)}) · ${verdict(s)}` : ''
            }`,
          ].join('<br/>')
        },
      },
      legend: {
        data: [
          { name: MODEL },
          { name: PERSIST, itemStyle: { color: NEUTRAL_SERIES.strong } },
          { name: BAND, icon: 'rect', itemStyle: { color: SERIES.blue, opacity: 0.25 } },
        ],
        left: 0,
      },
      grid: { left: 48, right: 16, top: 48, bottom: 28 },
      xAxis: { type: 'category', data: hs.map((s) => `+${s.horizon_h} giờ`), boundaryGap: false },
      yAxis: { type: 'value', name: 'Macro-F1 4 mức (%)', min: 0, max: 100 },
      series: [
        {
          name: 'ci-lo',
          type: 'line',
          stack: 'ci',
          stackStrategy: 'all',
          data: lo,
          symbol: 'none',
          lineStyle: { opacity: 0 },
          silent: true,
          tooltip: { show: false },
        },
        {
          name: BAND,
          type: 'line',
          stack: 'ci',
          stackStrategy: 'all',
          data: width,
          symbol: 'none',
          lineStyle: { opacity: 0 },
          areaStyle: { color: SERIES.blue, opacity: 0.14 },
          silent: true,
          tooltip: { show: false },
        },
        {
          name: PERSIST,
          type: 'line',
          color: NEUTRAL_SERIES.strong,
          symbol: 'rect',
          symbolSize: 7,
          lineStyle: { width: 2 },
          data: hs.map((s) => pts(s.persistence.macro_f1)),
        },
        {
          name: MODEL,
          type: 'line',
          color: SERIES.blue,
          symbolSize: 8,
          lineStyle: { width: 2.5 },
          z: 4,
          data: hs.map((s) => pts(s.model.macro_f1)),
        },
      ],
    }
  }, [data])

  return (
    <Chart
      option={option}
      height={height}
      label={`Macro-F1 theo tầm báo, mô hình so với persistence: ${data.horizons
        .map((s) => `+${s.horizon_h} giờ ${pct(s.model.macro_f1)} so với ${pct(s.persistence.macro_f1)}`)
        .join(', ')}.`}
    />
  )
}

/** "Giờ đổi mức": share of such hours and how often each forecaster gets them right. */
export function ChangeHoursTable({ data }: { data: AlertV3Horizons }) {
  return (
    <Table.ScrollContainer minWidth={480}>
      <Table fz="xs" verticalSpacing={2} horizontalSpacing={6} withRowBorders={false} className="tabular">
        <Table.Thead>
          <Table.Tr>
            <Table.Th w={150}>Tầm (giờ)</Table.Th>
            {data.horizons.map((s) => (
              <Table.Th key={s.horizon_h} ta="right">
                +{s.horizon_h}
              </Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          <Table.Tr>
            <Table.Td c={INK.secondary} style={{ whiteSpace: 'nowrap' }}>
              Giờ đổi mức / tổng
            </Table.Td>
            {data.horizons.map((s) => (
              <Table.Td key={s.horizon_h} ta="right">
                {pct(s.share_change, 0)}
              </Table.Td>
            ))}
          </Table.Tr>
          <Table.Tr>
            <Table.Td c={INK.secondary} style={{ whiteSpace: 'nowrap' }}>
              Đúng ở giờ đổi mức: mô hình
            </Table.Td>
            {data.horizons.map((s) => (
              <Table.Td key={s.horizon_h} ta="right" fw={600}>
                {pct(s.acc_change_model, 0)}
              </Table.Td>
            ))}
          </Table.Tr>
          <Table.Tr>
            <Table.Td c={INK.secondary} style={{ whiteSpace: 'nowrap' }}>
              persistence
            </Table.Td>
            {data.horizons.map((s) => (
              <Table.Td key={s.horizon_h} ta="right" c="dimmed">
                {pct(s.acc_change_persistence, 0)}
              </Table.Td>
            ))}
          </Table.Tr>
          <Table.Tr>
            <Table.Td c={INK.secondary} style={{ whiteSpace: 'nowrap' }}>
              Đúng ở giờ giữ mức: mô hình
            </Table.Td>
            {data.horizons.map((s) => (
              <Table.Td key={s.horizon_h} ta="right">
                {pct(s.acc_stay_model, 0)}
              </Table.Td>
            ))}
          </Table.Tr>
          <Table.Tr>
            <Table.Td c={INK.secondary} style={{ whiteSpace: 'nowrap' }}>
              persistence
            </Table.Td>
            {data.horizons.map((s) => (
              <Table.Td key={s.horizon_h} ta="right" c="dimmed">
                {pct(s.acc_stay_persistence, 0)}
              </Table.Td>
            ))}
          </Table.Tr>
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}
