import { Anchor, Badge, CloseButton, Group, Pagination, SegmentedControl, Select, Table, Text } from '@mantine/core'
import { useEffect, useState } from 'react'
import { fetchAlarms, type AlarmList, type QualityMode } from '../api/quality'
import { fmtNum, fmtSigned } from '../format'
import { Dot } from './Pm25Badge'
import { Panel } from './Panel'
import {
  fmtDay,
  fmtHour,
  REASON_GROUP_CODES,
  REASON_GROUPS,
  reasonStyle,
  SPIKE_DIRECTION,
  type AlarmFilter,
  type AlarmSort,
  type ReasonGroup,
} from './QualityShared'
import { EmptyState, ErrorAlert, LoadingBlock } from './States'

/** Rows fetched per query (sorted server-side) and rows shown per page. */
const LIMIT = 200
const PAGE = 10

type Props = {
  mode: QualityMode
  stations: { station_key: number; station_name: string }[]
  filter: AlarmFilter
  onFilter: (filter: AlarmFilter) => void
  sort: AlarmSort
  onSort: (sort: AlarmSort) => void
  /** Open this hour on the observed-vs-virtual chart. */
  onPickHour: (stationKey: number, hour: string) => void
}

function windowLabel(start: string, end: string) {
  if (start.slice(0, 7) === end.slice(0, 7) && start.slice(8, 10) === '01') return `Tháng ${start.slice(5, 7)}/${start.slice(0, 4)}`
  return `${fmtDay(start)} – ${fmtDay(end)}`
}

/** Flagged station-hours, largest gap or newest first; a row opens the hour on the chart. */
export function QualitySuspectHours({ mode, stations, filter, onFilter, sort, onSort, onPickHour }: Props) {
  const [result, setResult] = useState<{ key: string; data: AlarmList | null; error: string | null } | null>(null)
  const [page, setPage] = useState<{ key: string; n: number }>({ key: '', n: 1 })
  const key = JSON.stringify([mode, filter, sort])

  useEffect(() => {
    let cancelled = false
    const [m, f, s] = JSON.parse(key) as [QualityMode, AlarmFilter, AlarmSort]
    const codes = REASON_GROUP_CODES[f.group]
    fetchAlarms({
      mode: m,
      station: f.station,
      start: f.start,
      end: f.end,
      reason: codes?.join(','),
      include_soft: f.group === 'SOFT',
      sort: s,
      limit: LIMIT,
    })
      .then((d) => !cancelled && setResult({ key, data: d, error: null }))
      .catch((e: Error) => !cancelled && setResult((r) => ({ key, data: r?.data ?? null, error: e.message })))
    return () => {
      cancelled = true
    }
  }, [key])

  const data = result?.data ?? null
  const busy = result != null && result.key !== key
  const rows = data?.rows ?? []
  const pages = Math.max(1, Math.ceil(rows.length / PAGE))
  // A new query starts on page 1.
  const n = page.key === result?.key ? Math.min(page.n, pages) : 1
  const shown = rows.slice((n - 1) * PAGE, n * PAGE)

  return (
    <Panel busy={busy}>
      <Group align="center" gap="sm" mb="md" wrap="wrap">
        <Select
          aria-label="Trạm"
          placeholder="Tất cả trạm"
          data={stations.map((s) => ({ value: String(s.station_key), label: s.station_name }))}
          value={filter.station != null ? String(filter.station) : null}
          onChange={(v) => onFilter({ ...filter, station: v ? Number(v) : null })}
          clearable
          w={180}
        />
        <Select
          aria-label="Lý do"
          data={REASON_GROUPS}
          value={filter.group}
          onChange={(v) => v && onFilter({ ...filter, group: v as ReasonGroup })}
          allowDeselect={false}
          w={210}
        />
        {filter.start && filter.end && (
          <Badge
            size="lg"
            color="gray"
            c="dark"
            rightSection={
              <CloseButton
                size="xs"
                aria-label="Bỏ lọc thời gian"
                onClick={() => onFilter({ ...filter, start: null, end: null })}
              />
            }
          >
            {windowLabel(filter.start, filter.end)}
          </Badge>
        )}
        <SegmentedControl
          ml="auto"
          aria-label="Sắp xếp"
          data={[
            { value: 'abs_z', label: 'Lệch nhất' },
            { value: 'time', label: 'Mới nhất' },
          ]}
          value={sort}
          onChange={(v) => onSort(v as AlarmSort)}
        />
      </Group>

      {result?.error && <ErrorAlert title="Không tải được danh sách giờ nghi hỏng" message={result.error} />}
      {!data ? (
        result?.error ? null : <LoadingBlock height={360} />
      ) : !rows.length ? (
        <EmptyState title="Không có giờ nào khớp bộ lọc" description="Thử bỏ lọc trạm, lý do hoặc thời gian." />
      ) : (
        <>
          <Table.ScrollContainer minWidth={720}>
            <Table highlightOnHover withTableBorder verticalSpacing={5}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Giờ</Table.Th>
                  <Table.Th>Trạm</Table.Th>
                  <Table.Th>Lý do</Table.Th>
                  <Table.Th ta="right">Số đo (µg/m³)</Table.Th>
                  <Table.Th ta="right">Trạm ảo (µg/m³)</Table.Th>
                  <Table.Th ta="right">Độ lệch (z)</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shown.map((r) => (
                  <Table.Tr
                    key={`${r.station_key}|${r.event_time_local}`}
                    onClick={() => onPickHour(r.station_key, r.event_time_local)}
                    style={{ cursor: 'pointer' }}
                  >
                    <Table.Td>
                      {/* A real button for keyboard users; its click bubbles to the row. */}
                      <Anchor
                        component="button"
                        type="button"
                        size="sm"
                        className="tabular"
                        aria-label={`Xem ${r.station_name} lúc ${fmtHour(r.event_time_local)} trên biểu đồ`}
                      >
                        {fmtHour(r.event_time_local)}
                      </Anchor>
                    </Table.Td>
                    <Table.Td>{r.station_name}</Table.Td>
                    <Table.Td>
                      <Group gap="sm" wrap="nowrap">
                        {r.reason_codes.map((code) => {
                          const f = reasonStyle(code)
                          return (
                            <Group key={code} gap={6} wrap="nowrap">
                              <Dot color={f.color} />
                              <Text size="sm" c={f.muted ? 'dimmed' : undefined}>
                                {f.label}
                                {SPIKE_DIRECTION[code] && (
                                  <Text span size="xs" c="dimmed">
                                    {' '}
                                    ({SPIKE_DIRECTION[code]})
                                  </Text>
                                )}
                              </Text>
                            </Group>
                          )
                        })}
                      </Group>
                    </Table.Td>
                    <Table.Td ta="right">{fmtNum(r.observed_pm25)}</Table.Td>
                    <Table.Td ta="right">{fmtNum(r.virtual_pm25)}</Table.Td>
                    <Table.Td ta="right">{fmtSigned(r.z)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          <Group justify="space-between" align="center" mt="sm" gap="sm" wrap="wrap">
            <Text size="xs" c="dimmed">
              {fmtNum(data.total, 0)} giờ khớp bộ lọc
              {rows.length < data.total
                ? ` · xem ${fmtNum(rows.length, 0)} giờ ${sort === 'abs_z' ? 'lệch nhất' : 'mới nhất'}`
                : ''}
              {filter.group === 'SOFT' ? ' · cờ mềm, không tính là báo động' : ''}. Bấm một dòng để xem trên biểu đồ.
            </Text>
            {pages > 1 && (
              <Pagination size="sm" total={pages} value={n} onChange={(v) => setPage({ key, n: v })} />
            )}
          </Group>
        </>
      )}
    </Panel>
  )
}
