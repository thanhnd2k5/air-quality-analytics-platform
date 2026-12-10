import { Grid, Table, Text } from '@mantine/core'
import { useMemo } from 'react'
import type { AblationRow, AnnualAuditPoint } from '../api/policy'
import { fmtNum, fmtSigned } from '../format'
import { INK, SERIES } from '../theme'
import { Chart } from './Chart'
import { Panel } from './Panel'
import { lineKey, orderPollutants, polLabel } from './PolicyShared'

type Line = { name: string; color: string; value: (a: AnnualAuditPoint) => number | null }

function lines(pollutant: string): Line[] {
  return [
    { name: `${polLabel(pollutant)} đã trừ thời tiết`, color: SERIES.blue, value: (a) => a.norm_index_2013 },
    { name: 'Phát thải theo EDGAR', color: SERIES.orange, value: (a) => a.edgar_key_total_index },
    { name: 'Phát thải theo MEIC', color: SERIES.aqua, value: (a) => a.meic_emission_index },
  ]
}

function InventoryChart({ annual, pollutant, base }: { annual: AnnualAuditPoint[]; pollutant: string; base: number }) {
  const option = useMemo(() => {
    const ls = lines(pollutant)
    const tooltip = (params: { dataIndex: number }[]) => {
      const a = annual[params[0]?.dataIndex ?? -1]
      if (!a) return ''
      const sectors = [
        ['năng lượng', a.edgar_energy_index],
        ['công nghiệp', a.edgar_industry_index],
        ['dân dụng', a.edgar_residential_index],
        ['giao thông', a.edgar_traffic_index],
      ] as const
      return [
        `<b>Năm ${a.year}</b> <span style="color:${INK.muted}">(${base} = 100)</span>`,
        ...ls.map((l) => `${lineKey(l.color)}<b>${fmtNum(l.value(a), 1)}</b> ${l.name}`),
        `<span style="color:${INK.muted}">EDGAR theo ngành: ${sectors.map(([n, v]) => `${n} ${fmtNum(v, 0)}`).join(' · ')}</span>`,
      ].join('<br/>')
    }
    const all = annual.flatMap((a) => ls.map((l) => l.value(a))).filter((v): v is number => v != null)
    return {
      tooltip: { trigger: 'axis', formatter: tooltip },
      legend: { type: 'plain', left: 0, data: ls.map((l) => l.name) },
      grid: { left: 8, right: 48, top: 64, bottom: 4, containLabel: true },
      xAxis: { type: 'category', data: annual.map((a) => String(a.year)), boundaryGap: false },
      yAxis: {
        type: 'value',
        name: `Chỉ số (${base} = 100)`,
        min: Math.floor(Math.min(...all) / 10) * 10,
        max: Math.ceil(Math.max(...all) / 10) * 10,
      },
      series: ls.map((l, i) => ({
        name: l.name,
        type: 'line',
        data: annual.map((a) => {
          const v = l.value(a)
          return v == null ? null : Number(v.toFixed(1))
        }),
        symbolSize: 8,
        z: 10 - i,
        lineStyle: { color: l.color, width: 2 },
        itemStyle: { color: l.color, borderColor: INK.surface, borderWidth: 2 },
        // Each line is named by its last value at the right end (the aqua line needs a visible label).
        endLabel: {
          show: true,
          formatter: (p: { value: number | null }) => fmtNum(p.value, 0),
          color: INK.secondary,
          fontSize: 11,
          distance: 6,
        },
        labelLayout: { moveOverlap: 'shiftY' },
      })),
    }
  }, [annual, pollutant, base])

  return (
    <Chart
      option={option}
      height={320}
      label={`Chỉ số ${polLabel(pollutant)} đã trừ thời tiết so với tổng phát thải theo EDGAR và MEIC, năm đầu = 100.`}
    />
  )
}

/** Steps of the model: each column adds one group of weather data to the one before. */
const HEAD = ['Chất', 'Thời tiết mặt đất', '+ Lớp trộn, mây', '+ Đường đi khối khí', 'Tăng']
// The app's table headers do not wrap; these are long and must fit the panel.
const WRAP = { whiteSpace: 'normal', lineHeight: 1.3, verticalAlign: 'bottom' } as const

function AblationTable({ rows, selected }: { rows: AblationRow[]; selected: string }) {
  const byPol = new Map(rows.map((r) => [r.pollutant, r]))
  return (
    <Table withTableBorder horizontalSpacing="sm" layout="fixed">
      <Table.Thead>
        <Table.Tr>
          {HEAD.map((h, i) => (
            <Table.Th key={h} ta={i ? 'right' : undefined} w={i === 0 || i === HEAD.length - 1 ? '15%' : undefined} style={WRAP}>
              {h}
            </Table.Th>
          ))}
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {orderPollutants(rows.map((r) => r.pollutant)).map((p) => {
          const r = byPol.get(p)
          if (!r) return null
          const sel = p === selected
          return (
            <Table.Tr key={p} fw={sel ? 650 : undefined} bg={sel ? 'gray.1' : undefined}>
              <Table.Td>{polLabel(p)}</Table.Td>
              <Table.Td ta="right" className="tabular">
                {fmtNum(r.m0_r2, 2)}
              </Table.Td>
              <Table.Td ta="right" className="tabular">
                {fmtNum(r.m1_r2, 2)}
              </Table.Td>
              <Table.Td ta="right" className="tabular">
                {fmtNum(r.m2_r2, 2)}
              </Table.Td>
              <Table.Td ta="right" className="tabular">
                {fmtSigned(r.delta_r2_total, 2)}
              </Table.Td>
            </Table.Tr>
          )
        })}
      </Table.Tbody>
    </Table>
  )
}

/** Two checks: the weather-removed series against emission inventories, and the R² of each model step. */
export function PolicyCheck({
  annual,
  ablation,
  pollutant,
}: {
  annual: AnnualAuditPoint[]
  ablation: AblationRow[]
  pollutant: string
}) {
  const base = annual[0]?.year
  const end = annual[annual.length - 1]
  return (
    <Grid gap="md" align="stretch">
      <Grid.Col span={{ base: 12, lg: 7 }}>
        <Panel
          h="100%"
          title="So với kiểm kê phát thải, toàn Bắc Kinh"
          description={
            end && (
              <>
                Năm {end.year} ({base} = 100): {polLabel(pollutant)} đã trừ thời tiết {fmtNum(end.norm_index_2013, 1)}; phát
                thải theo EDGAR {fmtNum(end.edgar_key_total_index, 1)}, theo MEIC {fmtNum(end.meic_emission_index, 1)}.
              </>
            )
          }
        >
          <InventoryChart annual={annual} pollutant={pollutant} base={base} />
        </Panel>
      </Grid.Col>
      <Grid.Col span={{ base: 12, lg: 5 }}>
        <Panel
          h="100%"
          title="Thêm dữ liệu khí tượng giúp mô hình đến đâu"
          description="R² là phần dao động theo giờ mà mô hình giải thích được (0 → 1), chấm trên những ngày mô hình chưa thấy."
        >
          <AblationTable rows={ablation} selected={pollutant} />
          <Text size="xs" c="dimmed" mt="sm">
            Mỗi cột thêm một nhóm dữ liệu vào cột trước; “Tăng” là chênh giữa cột cuối và cột đầu.
          </Text>
        </Panel>
      </Grid.Col>
    </Grid>
  )
}
