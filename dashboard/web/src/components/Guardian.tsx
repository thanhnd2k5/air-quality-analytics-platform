// Người gác dữ liệu: shared pieces for /phat-lai, /nguoi-gac and /may-do-hong.
// Every number comes from /api/quality/guardian (artifacts/quality/guardian, scripts/run_guardian.py).
import { Badge, Box, Group, Paper, ScrollArea, Stack, Text } from '@mantine/core'
import { useMemo } from 'react'
import {
  type GuardianFault,
  type GuardianNotification,
  type GuardianSeries,
  type GuardianWindow,
  type Severity,
} from '../api/guardian'
import { INK, NEUTRAL_SERIES, SERIES, STATUS } from '../theme'
import { Chart } from './Chart'
import { fmt, hourShort, pct, SEVERITY_COLOR, SIM_LABEL_FALLBACK, toIso } from './guardianShared'

export function SeverityBadge({ s }: { s: Severity }) {
  return (
    <Badge
      variant="light"
      color="gray"
      radius="sm"
      leftSection={<Box w={8} h={8} style={{ borderRadius: 4, background: SEVERITY_COLOR[s] }} />}
      styles={{ label: { color: INK.primary, textTransform: 'none', fontWeight: 600 } }}
    >
      {s}
    </Badge>
  )
}

export function SimLabel({ label }: { label?: string | null }) {
  return (
    <Badge variant="outline" color="orange" radius="sm" styles={{ label: { textTransform: 'none' } }}>
      {label ?? SIM_LABEL_FALLBACK}
    </Badge>
  )
}

/** "~~3~~ → 461 µg/m³": the flagged reading struck through, then the value the alert uses. */
export function NotificationText({ n }: { n: GuardianNotification }) {
  return (
    <>
      <Text span inherit td="line-through" c="dimmed">
        {fmt(n.observed_pm25)}
      </Text>{' '}
      → {fmt(n.pm25_used)} µg/m³
    </>
  )
}

export function NotificationCard({
  n,
  latest,
  onOpen,
}: {
  n: GuardianNotification
  latest?: boolean
  onOpen?: () => void
}) {
  return (
    <Paper
      withBorder
      p="sm"
      style={{ cursor: onOpen ? 'pointer' : undefined, borderColor: latest ? SEVERITY_COLOR[n.severity] : undefined }}
      onClick={onOpen}
      role={onOpen ? 'button' : undefined}
      aria-label={`${n.station_name} lúc ${hourShort(n.issued_at)}`}
    >
      <Group justify="space-between" gap="xs">
        <Group gap={6}>
          <SeverityBadge s={n.severity} />
          {n.kind === 'escalation' && (
            <Badge variant="outline" color="gray" radius="sm" styles={{ label: { textTransform: 'none' } }}>
              Nâng mức
            </Badge>
          )}
        </Group>
        <Text size="xs" c="dimmed">
          {hourShort(n.issued_at)}
        </Text>
      </Group>
      <Text size="sm" fw={600} mt={6}>
        {n.station_name} · {n.detectors_vi}
      </Text>
      <Text size="sm">
        Số đo{' '}
        <Text span inherit td="line-through" c="dimmed">
          {fmt(n.observed_pm25)}
        </Text>{' '}
        → dùng {fmt(n.pm25_used)} µg/m³
      </Text>
      {n.p_raw != null && n.p_sub != null && (
        <Text size="sm">
          Cảnh báo giờ tới {pct(n.p_raw)} → {pct(n.p_sub)}
        </Text>
      )}
      <Text size="xs" c="dimmed" mt={2}>
        {n.action}
      </Text>
    </Paper>
  )
}

/** What the t+1 alert sees at this hour for one station: raw (struck through when flagged) vs the value used. */
export function AlertNow({ s, i }: { s: GuardianSeries; i: number }) {
  const flagged = s.alarm[i]
  const decision = (p: number | null) => (p == null ? '—' : p >= 0.5 ? 'Cảnh báo' : 'Không cảnh báo')
  const sev = s.severity[i]
  return (
    <Group justify="space-between" align="flex-end" wrap="wrap" gap="md">
      <Stack gap={0}>
        <Text size="xs" c="dimmed">Số đo</Text>
        <Text fz={20} fw={650}>
          <Text span inherit td={flagged ? 'line-through' : undefined} c={flagged ? 'dimmed' : undefined}>
            {fmt(s.observed[i])}
          </Text>{' '}
          <Text span size="xs" c="dimmed">µg/m³</Text>
        </Text>
      </Stack>
      <Stack gap={0}>
        <Text size="xs" c="dimmed">Cảnh báo dùng</Text>
        <Text fz={20} fw={650}>
          {fmt(flagged ? s.used[i] : s.observed[i])}{' '}
          <Text span size="xs" c="dimmed">{flagged ? 'số ước lượng' : 'số đo'}</Text>
        </Text>
      </Stack>
      {flagged && s.p_sub[i] != null && (
        <Stack gap={0}>
          <Text size="xs" c="dimmed">Giờ tới vượt 115?</Text>
          <Text fz={20} fw={650}>
            {decision(s.p_sub[i])}{' '}
            <Text span size="xs" c="dimmed">
              ({pct(s.p_raw[i])} → {pct(s.p_sub[i])})
            </Text>
          </Text>
        </Stack>
      )}
      {flagged && sev ? (
        <SeverityBadge s={sev} />
      ) : (
        <Badge variant="light" color="gray" radius="sm" styles={{ label: { textTransform: 'none' } }}>
          Không có cờ
        </Badge>
      )}
    </Group>
  )
}

/** PM2.5 of one station up to the hour being viewed: reading, virtual station, flagged hours and the value used. */
export function GuardianStationChart({
  s,
  hours,
  i,
  name,
  height = 260,
}: {
  s: GuardianSeries
  hours: string[]
  i: number
  name: string
  height?: number
}) {
  const option = useMemo(() => {
    const upTo = <T,>(f: (k: number) => T) => hours.map((_, k) => (k <= i ? f(k) : null))
    const injected = s.injected ?? null
    const series: Record<string, unknown>[] = [
      {
        name: 'Số đo',
        type: 'line',
        data: upTo((k) => s.observed[k]),
        showSymbol: false,
        lineStyle: { width: 2, color: SERIES.blue },
        itemStyle: { color: SERIES.blue },
        markLine: {
          symbol: 'none',
          silent: true,
          data: [
            {
              yAxis: 115,
              lineStyle: { type: 'dashed', color: INK.muted },
              label: { formatter: 'Ngưỡng 115', color: INK.muted, position: 'insideEndTop' },
            },
            { xAxis: i, lineStyle: { type: 'solid', color: INK.primary, width: 1 }, label: { show: false } },
          ],
        },
      },
      {
        name: 'Trạm ảo',
        type: 'line',
        data: upTo((k) => (s.virtual[k] == null ? null : Math.round(s.virtual[k]!))),
        showSymbol: false,
        lineStyle: { width: 2, type: 'dashed', color: NEUTRAL_SERIES.strong },
        itemStyle: { color: NEUTRAL_SERIES.strong },
      },
      {
        name: 'Giờ bị gắn cờ',
        type: 'scatter',
        data: upTo((k) => (s.alarm[k] ? s.observed[k] : null)),
        symbolSize: 10,
        itemStyle: { color: STATUS.critical, borderColor: INK.surface, borderWidth: 2 },
        z: 5,
      },
      {
        name: 'Số thay',
        type: 'scatter',
        symbol: 'diamond',
        data: upTo((k) => (s.alarm[k] && s.used[k] != null ? Math.round(s.used[k]!) : null)),
        symbolSize: 12,
        itemStyle: { color: SERIES.orange, borderColor: INK.surface, borderWidth: 2 },
        z: 6,
      },
    ]
    if (injected?.some(Boolean)) {
      series.push({
        name: 'Giờ bị tiêm lỗi',
        type: 'scatter',
        symbol: 'emptyCircle',
        data: upTo((k) => (injected[k] ? s.observed[k] : null)),
        symbolSize: 14,
        itemStyle: { color: NEUTRAL_SERIES.strong, borderWidth: 1.5 },
        z: 4,
      })
    }
    return {
      grid: { left: 48, right: 16, top: 40, bottom: 32 },
      legend: { data: series.map((x) => x.name as string) },
      tooltip: { trigger: 'axis' },
      xAxis: { type: 'category', data: hours.map(hourShort), axisLabel: { interval: 11 } },
      yAxis: { type: 'value', name: 'µg/m³', min: 0 },
      series,
    }
  }, [s, hours, i])
  return <Chart option={option} height={height} label={`PM2.5 của ${name}: số đo và trạm ảo theo giờ`} />
}

function FaultLine({ f, hour, onOpen }: { f: GuardianFault; hour: string; onOpen?: () => void }) {
  const started = toIso(f.start) <= hour
  let status: { text: string; color?: string }
  if (!started) status = { text: 'chưa xảy ra' }
  else if (f.detected && f.first_alarm_at && toIso(f.first_alarm_at) <= hour)
    status = { text: `Bắt được lúc ${hourShort(f.first_alarm_at)}`, color: INK.primary }
  else if (!f.detected && toIso(f.end) < hour) status = { text: 'Bỏ sót', color: STATUS.critical }
  else status = { text: 'chưa phát hiện' }
  return (
    <Group
      justify="space-between"
      gap="xs"
      wrap="nowrap"
      onClick={onOpen}
      style={{ cursor: onOpen ? 'pointer' : undefined }}
    >
      <Text size="xs">
        {f.fault_vi} · {f.station_name} · {hourShort(f.start)}
      </Text>
      <Text size="xs" fw={600} c={status.color ?? 'dimmed'} style={{ whiteSpace: 'nowrap' }}>
        {status.text}
      </Text>
    </Group>
  )
}

/** Notifications issued up to `hour` (newest first); with the simulation, the injected faults and their outcome. */
export function GuardianFeed({
  data,
  hour,
  onOpen,
  maxHeight = 420,
}: {
  data: GuardianWindow
  hour: string
  onOpen?: (station: string, hour: string) => void
  maxHeight?: number
}) {
  const issued = data.notifications.filter((n) => toIso(n.issued_at) <= hour).reverse()
  return (
    <Stack gap="sm">
      {data.simulated && (
        <Stack gap={6}>
          <SimLabel label={data.label} />
          {data.faults.map((f) => (
            <FaultLine
              key={f.fault_id}
              f={f}
              hour={hour}
              onOpen={onOpen ? () => onOpen(f.station_name, toIso(f.first_alarm_at ?? f.start)) : undefined}
            />
          ))}
        </Stack>
      )}
      <ScrollArea.Autosize mah={maxHeight} type="auto" offsetScrollbars>
        <Stack gap="sm">
          {issued.length === 0 && (
            <Text size="sm" c="dimmed">
              Chưa có thông báo.
            </Text>
          )}
          {issued.map((n, k) => (
            <NotificationCard
              key={n.notification_id}
              n={n}
              latest={k === 0 && toIso(n.issued_at) === hour}
              onOpen={onOpen ? () => onOpen(n.station_name, toIso(n.issued_at)) : undefined}
            />
          ))}
        </Stack>
      </ScrollArea.Autosize>
    </Stack>
  )
}
