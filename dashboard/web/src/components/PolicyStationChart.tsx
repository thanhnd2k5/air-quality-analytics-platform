import { Accordion, Table, Text } from '@mantine/core'
import { useMemo } from 'react'
import type { StationAuditRow } from '../api/policy'
import { fmtAxis } from '../format'
import { INK, NEUTRAL_SERIES, SERIES } from '../theme'
import { Chart } from './Chart'
import { boxKey, levels, polLabel, signedPct, UNIT } from './PolicyShared'

/** Horizontal bar rounded at its data end: left for a fall, right for a rise. */
function radius(v: number) {
  return v < 0 ? [4, 0, 0, 4] : [0, 4, 4, 0]
}

function sortRows(rows: StationAuditRow[]) {
  return [...rows].sort((a, b) => a.norm_pct_change_2013_2017 - b.norm_pct_change_2013_2017)
}

/** % change per station, measured and weather-removed; the chosen station stands out. */
export function PolicyStationChart({
  rows,
  pollutant,
  selectedKey,
  cityPct,
  height = 360,
}: {
  rows: StationAuditRow[]
  pollutant: string
  /** station_key as a string, or null for the whole city */
  selectedKey: string | null
  cityPct: number | null
  height?: number
}) {
  const option = useMemo(() => {
    const sorted = sortRows(rows)
    const isSel = (r: StationAuditRow) => selectedKey != null && String(r.station_key) === selectedKey
    const fade = (r: StationAuditRow) => (selectedKey != null && !isSel(r) ? 0.4 : 1)
    const bars = [
      { name: 'Số đo', color: NEUTRAL_SERIES.soft, value: (r: StationAuditRow) => r.obs_pct_change_2013_2017 },
      { name: 'Đã trừ thời tiết', color: SERIES.blue, value: (r: StationAuditRow) => r.norm_pct_change_2013_2017 },
    ]
    const tooltip = (params: { dataIndex: number }[]) => {
      const r = sorted[params[0]?.dataIndex ?? -1]
      if (!r) return ''
      return [
        `<b>${r.station_name}</b> <span style="color:${INK.muted}">${r.district}</span>`,
        `${boxKey(SERIES.blue)}<b>${signedPct(r.norm_pct_change_2013_2017)}</b> đã trừ thời tiết (${levels(r.norm_seasonal_2013, r.norm_seasonal_2017, pollutant)})`,
        `${boxKey(NEUTRAL_SERIES.soft)}<b>${signedPct(r.obs_pct_change_2013_2017)}</b> số đo (${levels(r.observed_2013, r.observed_2017, pollutant)})`,
        `<span style="color:${INK.muted}">${UNIT}</span>`,
      ].join('<br/>')
    }
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: tooltip },
      legend: { type: 'plain', left: 0, data: bars.map((b) => b.name) },
      grid: { left: 8, right: 24, top: 64, bottom: 4, containLabel: true },
      xAxis: { type: 'value', axisLabel: { formatter: (v: number) => `${fmtAxis(v)}%` } },
      yAxis: {
        type: 'category',
        inverse: true,
        data: sorted.map((r) => r.station_name),
        axisLine: { onZero: false },
        // Station name, then its weather-removed change: the number sits beside the row, not on a thin bar.
        axisLabel: {
          formatter: (v: string, i: number) => {
            const r = sorted[i]
            if (!r) return v
            const s = isSel(r) ? 'Sel' : ''
            return `{name${s}|${v}}{val${s}|${signedPct(r.norm_pct_change_2013_2017)}}`
          },
          rich: {
            name: { color: INK.muted, fontSize: 11 },
            nameSel: { color: INK.primary, fontSize: 12, fontWeight: 700 },
            val: { color: INK.secondary, fontSize: 11, fontWeight: 600, width: 52, align: 'right' },
            valSel: { color: INK.primary, fontSize: 12, fontWeight: 700, width: 52, align: 'right' },
          },
        },
      },
      series: bars.map((b) => ({
        name: b.name,
        type: 'bar',
        barMaxWidth: 10,
        barGap: '20%',
        itemStyle: { color: b.color },
        data: sorted.map((r) => {
          const v = b.value(r)
          return {
            value: Number(v.toFixed(1)),
            itemStyle: { borderRadius: radius(v), opacity: fade(r) },
          }
        }),
        markLine:
          b.color === SERIES.blue && cityPct != null
            ? {
                symbol: 'none',
                silent: true,
                lineStyle: { color: INK.secondary, type: 'solid', width: 1 },
                label: { formatter: `Toàn Bắc Kinh ${signedPct(cityPct)}`, position: 'start', color: INK.secondary, fontSize: 11 },
                data: [{ xAxis: cityPct }],
              }
            : undefined,
      })),
    }
  }, [rows, pollutant, selectedKey, cityPct])

  return (
    <Chart
      option={option}
      height={height}
      label={`Phần trăm thay đổi ${polLabel(pollutant)} ở từng trạm: số đo và đã trừ thời tiết.`}
    />
  )
}

/** The same rows as numbers, plus the station's grid cell in the EDGAR inventory. */
export function PolicyStationTable({
  rows,
  pollutant,
  selectedKey,
}: {
  rows: StationAuditRow[]
  pollutant: string
  selectedKey: string | null
}) {
  return (
    <Accordion variant="default" chevronPosition="left">
      <Accordion.Item value="table" style={{ borderBottom: 0 }}>
        <Accordion.Control px={0}>
          <Text size="sm" fw={500}>
            Bảng số
          </Text>
        </Accordion.Control>
        <Accordion.Panel>
          <Table.ScrollContainer minWidth={560}>
            <Table striped withTableBorder>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Trạm</Table.Th>
                  <Table.Th ta="right">Đã trừ thời tiết</Table.Th>
                  <Table.Th ta="right">Số đo</Table.Th>
                  <Table.Th ta="right">Mức số đo ({UNIT})</Table.Th>
                  <Table.Th ta="right">Phát thải quanh trạm (EDGAR)</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {sortRows(rows).map((r) => {
                  const sel = selectedKey != null && String(r.station_key) === selectedKey
                  return (
                    <Table.Tr key={r.station_key} fw={sel ? 650 : undefined} bg={sel ? 'gray.1' : undefined}>
                      <Table.Td>
                        {r.station_name}{' '}
                        <Text span size="xs" c="dimmed">
                          {r.district}
                        </Text>
                      </Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {signedPct(r.norm_pct_change_2013_2017)}
                      </Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {signedPct(r.obs_pct_change_2013_2017)}
                      </Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {levels(r.observed_2013, r.observed_2017, pollutant)}
                      </Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {signedPct(r.edgar_pct_change_2013_2017)}
                      </Table.Td>
                    </Table.Tr>
                  )
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  )
}
