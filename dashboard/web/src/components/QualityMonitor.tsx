import { Accordion, Box, Group, List, Paper, SimpleGrid, Stack, Tabs, Text } from '@mantine/core'
import dayjs from 'dayjs'
import { useEffect, useState, type ReactNode } from 'react'
import { fetchAlarmSummary, type AlarmSummary, type QualityMode } from '../api/quality'
import { fmtNum } from '../format'
import { StatCard } from './Metric'
import { Dot } from './Pm25Badge'
import { QualityAlarmTable } from './QualityAlarmTable'
import {
  ALL_ALARMS,
  DEFAULT_CASE_LABEL,
  DEFAULT_FOCUS,
  fmtDay,
  monthBounds,
  REASON,
  REASON_GROUP_CODES,
  type AlarmFilter,
  type AlarmSort,
  type ReasonGroup,
  type VirtualFocus,
} from './QualityShared'
import { QualitySuspectHours } from './QualitySuspectHours'
import { QualityVirtualChart } from './QualityVirtualChart'
import { EmptyState, LoadingBlock } from './States'

type View = 'case' | 'months' | 'hours'

/** KPI tiles: all flagged hours, then one tile per alarm reason (hours, with episodes as the hint). */
function Kpis({ data }: { data: AlarmSummary }) {
  const sum = (codes: string[], k: 'flag_hours' | 'episodes') =>
    data.by_reason.filter((r) => codes.includes(r.reason_code)).reduce((s, r) => s + r[k], 0)
  const reasons: { group: ReasonGroup; code: string }[] = [
    { group: 'SPIKE', code: 'SPIKE_DROP' },
    { group: 'STUCK', code: 'STUCK' },
    { group: 'DRIFT', code: 'DRIFT' },
  ]
  return (
    <SimpleGrid cols={{ base: 2, md: 4 }} spacing="lg">
      <StatCard
        label="Giờ nghi hỏng"
        value={fmtNum(data.totals.alarm_station_hours, 0)}
        hint={`${fmtNum(data.totals.alarm_episodes, 0)} đợt · ${data.totals.stations_with_alarm}/${data.by_station.length} trạm`}
      />
      {reasons.map(({ group, code }) => {
        const codes = REASON_GROUP_CODES[group] ?? []
        return (
          <StatCard
            key={group}
            label={
              <Group gap={6} wrap="nowrap" component="span">
                <Dot color={REASON[code].color} />
                {REASON[code].label}
              </Group>
            }
            value={fmtNum(sum(codes, 'flag_hours'), 0)}
            unit="giờ"
            hint={`${fmtNum(sum(codes, 'episodes'), 0)} đợt`}
          />
        )
      })}
    </SimpleGrid>
  )
}

/** The only prose on the page, collapsed by default. */
function ReadingGuide({ stations }: { stations: number }) {
  const others = stations > 1 ? `${stations - 1} trạm còn lại` : 'các trạm còn lại'
  return (
    <Paper withBorder>
      <Accordion chevronPosition="left" variant="unstyled" px="xs">
        <Accordion.Item value="guide">
          <Accordion.Control>
            <Text fw={600} size="sm">
              Cách đọc
            </Text>
          </Accordion.Control>
          <Accordion.Panel>
            <List size="sm" spacing={6} c="dimmed" pb="xs">
              <List.Item>
                Trạm ảo: mức PM2.5 ước lượng cho một trạm từ {others} và thời tiết, không dùng số đo của chính trạm.
              </List.Item>
              <List.Item>
                Một giờ bị đánh dấu nghi hỏng khi số đo tụt hoặc nhảy xa trạm ảo, đứng yên khi các trạm khác thay đổi,
                hoặc lệch dần theo thời gian.
              </List.Item>
              <List.Item>
                Cảnh báo tức thời chỉ dùng số đo đến giờ đó; Duyệt lại được xem cả giờ sau, chỉ dùng để rà soát.
              </List.Item>
              <List.Item>
                “Lệch dần” còn yếu và có thể bật liền nhiều tuần (ví dụ Dongsi tháng 5–6/2016): xem là gợi ý kiểm tra,
                chưa chắc là hỏng.
              </List.Item>
              <List.Item>
                Số đo gốc trong kho giữ nguyên; “PM2.5 &gt; PM10” chỉ là cờ mềm để hiển thị.
              </List.Item>
            </List>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Paper>
  )
}

type Props = {
  mode: QualityMode
  /** Shown after the detail views, just above the reading guide (e.g. the page's recommendations). */
  beforeGuide?: ReactNode
}

/** H1 "máy đo có lúc hỏng": KPIs, then one view at a time (case chart, station × month, hour list). */
export function QualityMonitor({ mode, beforeGuide }: Props) {
  const [summary, setSummary] = useState<{ mode: QualityMode; data: AlarmSummary | null; error: string | null } | null>(
    null,
  )
  const [view, setView] = useState<View>('case')
  const [focus, setFocus] = useState<VirtualFocus>(DEFAULT_FOCUS)
  const [filter, setFilter] = useState<AlarmFilter>(ALL_ALARMS)
  const [sort, setSort] = useState<AlarmSort>('abs_z')
  const [year, setYear] = useState<number | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchAlarmSummary(mode)
      .then((d) => !cancelled && setSummary({ mode, data: d, error: null }))
      .catch((e: Error) => !cancelled && setSummary((s) => ({ mode, data: s?.data ?? null, error: e.message })))
    return () => {
      cancelled = true
    }
  }, [mode])

  const data = summary?.data ?? null
  const busy = summary != null && summary.mode !== mode
  const stations = data?.by_station ?? []

  const pickHour = (stationKey: number, hour: string) => {
    const start = dayjs(hour).subtract(36, 'hour').format('YYYY-MM-DDTHH:mm')
    setFocus({ station: stationKey, start, hours: 72, hour })
    setView('case')
  }
  const pickCell = (stationKey: number, y: number, month: number) => {
    const [start, end] = monthBounds(y, month)
    setFilter((f) => ({ ...f, station: stationKey, start, end }))
    setView('hours')
  }

  const caseLabel = focus.hour ? `Ca ${fmtDay(focus.hour)}` : focus.start ? `Ca ${fmtDay(focus.start)}` : DEFAULT_CASE_LABEL

  if (!data) {
    return summary?.error ? (
      <EmptyState title="Chưa có dữ liệu giám sát trạm đo" description={summary.error} />
    ) : (
      <LoadingBlock height={420} />
    )
  }

  return (
    <Stack gap="lg">
      <Box aria-busy={busy || undefined} style={{ opacity: busy ? 0.55 : 1, transition: 'opacity 150ms ease-out' }}>
        <Kpis data={data} />
      </Box>
      <Tabs value={view} onChange={(v) => v && setView(v as View)} keepMountedMode="display-none">
        <Tabs.List mb="md">
          <Tabs.Tab value="case">{caseLabel}</Tabs.Tab>
          <Tabs.Tab value="months">Theo trạm × tháng</Tabs.Tab>
          <Tabs.Tab value="hours">Danh sách giờ</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="case">
          <QualityVirtualChart
            focus={focus}
            onFocus={setFocus}
            mode={mode}
            stations={stations}
            minDay={data.first_hour?.slice(0, 10)}
            maxDay={data.last_hour?.slice(0, 10)}
          />
        </Tabs.Panel>
        <Tabs.Panel value="months">
          <QualityAlarmTable
            summary={data}
            group={filter.group}
            onGroup={(group) => setFilter((f) => ({ ...f, group }))}
            year={year}
            onYear={setYear}
            onPick={pickCell}
            busy={busy}
          />
        </Tabs.Panel>
        <Tabs.Panel value="hours">
          <QualitySuspectHours
            mode={mode}
            stations={stations}
            filter={filter}
            onFilter={setFilter}
            sort={sort}
            onSort={setSort}
            onPickHour={pickHour}
          />
        </Tabs.Panel>
      </Tabs>

      {beforeGuide}

      <ReadingGuide stations={stations.length} />
    </Stack>
  )
}
