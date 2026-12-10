import { Group, SegmentedControl, Select, Table, Text, Tooltip, UnstyledButton } from '@mantine/core'
import { useMemo } from 'react'
import type { AlarmSummary } from '../api/quality'
import { fmtNum } from '../format'
import { INK, SERIES } from '../theme'
import { Panel } from './Panel'
import { REASON_GROUP_CODES, REASON_GROUPS, type ReasonGroup } from './QualityShared'

type Props = {
  summary: AlarmSummary
  group: ReasonGroup
  onGroup: (group: ReasonGroup) => void
  year: number | null
  onYear: (year: number) => void
  /** A cell was picked: list that station's flagged hours in that month. */
  onPick: (stationKey: number, year: number, month: number) => void
  busy?: boolean
}

type Cell = { hours: number; episodes: number }

/** Sequential shading in one hue (the series blue), light → darker with the count. */
function shade(value: number, max: number) {
  if (!value || !max) return undefined
  const alpha = 0.08 + 0.4 * Math.sqrt(value / max)
  const hex = SERIES.blue.replace('#', '')
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16))
  return `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(3)})`
}

function yearsBetween(first: string | null, last: string | null) {
  if (!first || !last) return []
  const out: number[] = []
  for (let y = Number(first.slice(0, 4)); y <= Number(last.slice(0, 4)); y++) out.push(y)
  return out
}

function monthsOf(year: number, first: string, last: string) {
  const lo = year === Number(first.slice(0, 4)) ? Number(first.slice(5, 7)) : 1
  const hi = year === Number(last.slice(0, 4)) ? Number(last.slice(5, 7)) : 12
  return Array.from({ length: hi - lo + 1 }, (_, i) => lo + i)
}

/** Flagged station-hours per station × month of one year, for the chosen reason. */
export function QualityAlarmTable({ summary, group, onGroup, year: picked, onYear, onPick, busy }: Props) {
  const years = useMemo(() => yearsBetween(summary.first_hour, summary.last_hour), [summary])
  // Opens on the year of the 20/12/2016 case when the data reach it.
  const year = picked ?? (years.includes(2016) ? 2016 : (years[years.length - 1] ?? 2016))
  const months = summary.first_hour && summary.last_hour ? monthsOf(year, summary.first_hour, summary.last_hour) : []

  const cells = useMemo(() => {
    const codes = REASON_GROUP_CODES[group]
    const map = new Map<string, Cell>()
    for (const m of summary.months) {
      if (m.year !== year) continue
      if (codes ? !codes.includes(m.reason_code) : m.reason_code !== 'ALL') continue
      const key = `${m.station_key}|${m.month}`
      const c = map.get(key) ?? { hours: 0, episodes: 0 }
      c.hours += m.flag_hours
      c.episodes += m.episodes
      map.set(key, c)
    }
    return map
  }, [summary, group, year])

  const max = Math.max(0, ...[...cells.values()].map((c) => c.hours))
  const stationTotal = (key: number) => months.reduce((s, m) => s + (cells.get(`${key}|${m}`)?.hours ?? 0), 0)
  const monthTotal = (m: number) =>
    summary.by_station.reduce((s, st) => s + (cells.get(`${st.station_key}|${m}`)?.hours ?? 0), 0)
  const grand = months.reduce((s, m) => s + monthTotal(m), 0)
  const soft = group === 'SOFT'

  return (
    <Panel busy={busy}>
      <Group justify="space-between" align="center" gap="sm" mb="md" wrap="wrap">
        <Text size="sm" c="dimmed">
          Số giờ nghi hỏng mỗi tháng; ô càng đậm càng nhiều giờ. Bấm một ô để xem từng giờ.
        </Text>
        <Group gap="sm" wrap="wrap">
          <Select
            aria-label="Lý do"
            data={REASON_GROUPS}
            value={group}
            onChange={(v) => v && onGroup(v as ReasonGroup)}
            allowDeselect={false}
            w={210}
          />
          <SegmentedControl
            aria-label="Năm"
            data={years.map((y) => ({ value: String(y), label: String(y) }))}
            value={String(year)}
            onChange={(v) => onYear(Number(v))}
          />
        </Group>
      </Group>

      <Table.ScrollContainer minWidth={760}>
        <Table withTableBorder highlightOnHover verticalSpacing={3}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Trạm</Table.Th>
              {months.map((m) => (
                <Table.Th key={m} ta="center">
                  T{m}
                </Table.Th>
              ))}
              <Table.Th ta="right">Cả năm</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {summary.by_station.map((st) => (
              <Table.Tr key={st.station_key}>
                <Table.Td fw={500}>{st.station_name}</Table.Td>
                {months.map((m) => {
                  const c = cells.get(`${st.station_key}|${m}`)
                  const hours = c?.hours ?? 0
                  return (
                    <Table.Td key={m} ta="center" p={0} style={{ background: shade(hours, max) }}>
                      {hours ? (
                        <Tooltip
                          label={`${st.station_name}, ${String(m).padStart(2, '0')}/${year}: ${fmtNum(hours, 0)} giờ${
                            soft ? '' : `, ${fmtNum(c?.episodes ?? 0, 0)} đợt`
                          }`}
                        >
                          <UnstyledButton
                            onClick={() => onPick(st.station_key, year, m)}
                            w="100%"
                            py={3}
                            px={4}
                            fz="sm"
                            aria-label={`${st.station_name} tháng ${m}/${year}: ${hours} giờ, xem danh sách`}
                          >
                            {fmtNum(hours, 0)}
                          </UnstyledButton>
                        </Tooltip>
                      ) : (
                        <Text span size="sm" c={INK.axis} aria-label="0">
                          ·
                        </Text>
                      )}
                    </Table.Td>
                  )
                })}
                <Table.Td ta="right" fw={600}>
                  {fmtNum(stationTotal(st.station_key), 0)}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
          <Table.Tfoot>
            <Table.Tr>
              <Table.Th>{summary.by_station.length} trạm</Table.Th>
              {months.map((m) => (
                <Table.Th key={m} ta="center">
                  {fmtNum(monthTotal(m), 0)}
                </Table.Th>
              ))}
              <Table.Th ta="right">{fmtNum(grand, 0)}</Table.Th>
            </Table.Tr>
          </Table.Tfoot>
        </Table>
      </Table.ScrollContainer>
    </Panel>
  )
}
