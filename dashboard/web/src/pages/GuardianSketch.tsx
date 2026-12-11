// SKETCH: "Người gác dữ liệu" flow on simulated numbers (plan step 0), for the team to review the
// layout. Route /phac-thao-nguoi-gac. Replace with the real flow (steps B → C → D → A) later.
import {
  Accordion,
  ActionIcon,
  Alert,
  Badge,
  Box,
  Button,
  Grid,
  Group,
  List,
  Paper,
  ScrollArea,
  Select,
  Slider,
  Stack,
  Text,
  Title,
} from '@mantine/core'
import { IconInfoCircle, IconPlayerPause, IconPlayerPlay } from '@tabler/icons-react'
import { useEffect, useMemo, useState } from 'react'
import { Chart } from '../components/Chart'
import { PageHeader } from '../components/PageHeader'
import { INK, NEUTRAL_SERIES, SERIES, STATUS } from '../theme'
import {
  ALERT_THRESHOLD,
  buildSketch,
  DETECTOR_LABEL,
  HOURS,
  hourLabel,
  SCENARIOS,
  SEVERITY_LABEL,
  STATIONS,
  type HourRow,
  type Notification,
  type Severity,
} from './guardianSketchData'

const SEVERITY_COLOR: Record<Severity, string> = {
  critical: STATUS.critical,
  notable: STATUS.serious,
  watch: NEUTRAL_SERIES.soft,
}

const fmt = (n: number) => Math.round(n).toLocaleString('vi-VN')
const pct = (p: number) => `${Math.round(p * 100)}%`
const shortHour = (t: number) => `N${Math.floor(t / 24) + 1} ${String(t % 24).padStart(2, '0')}h`
const stationName = (id: string) => STATIONS.find((s) => s.id === id)!.name

function SeverityBadge({ s }: { s: Severity }) {
  return (
    <Badge
      variant="light"
      color="gray"
      radius="sm"
      leftSection={<Box w={8} h={8} style={{ borderRadius: 4, background: SEVERITY_COLOR[s] }} />}
      styles={{ label: { color: INK.primary, textTransform: 'none', fontWeight: 600 } }}
    >
      {SEVERITY_LABEL[s]}
    </Badge>
  )
}

/** PM2.5 of one station up to "now": measured, virtual station, value the alert uses on flagged hours. */
function StationChart({ rows, now, name }: { rows: HourRow[]; now: number; name: string }) {
  const option = useMemo(() => {
    const upTo = <T,>(f: (r: HourRow) => T) => rows.map((r) => (r.t <= now ? f(r) : null))
    return {
      grid: { left: 48, right: 24, top: 56, bottom: 36 },
      legend: { data: ['Số đo', 'Trạm ảo', 'Giờ bị gắn cờ', 'Số thay'] },
      tooltip: {
        trigger: 'axis',
        formatter: (ps: { dataIndex: number }[]) => {
          const r = rows[ps[0].dataIndex]
          if (r.t > now) return hourLabel(r.t)
          const flag = r.flagged
            ? `<br/><b>Có cờ</b> · ${SEVERITY_LABEL[r.severity!]} · cảnh báo dùng ${fmt(r.used)}`
            : '<br/>Không có cờ'
          return `${hourLabel(r.t)}<br/>Số đo: ${fmt(r.raw)} µg/m³<br/>Trạm ảo: ${fmt(r.virtual)} µg/m³${flag}`
        },
      },
      xAxis: { type: 'category', data: rows.map((r) => shortHour(r.t)), axisLabel: { interval: 5 } },
      yAxis: { type: 'value', name: 'PM2.5 (µg/m³)', min: 0 },
      series: [
        {
          name: 'Số đo',
          type: 'line',
          data: upTo((r) => r.raw),
          showSymbol: false,
          lineStyle: { width: 2, color: SERIES.blue },
          itemStyle: { color: SERIES.blue },
          markLine: {
            symbol: 'none',
            silent: true,
            data: [
              {
                yAxis: ALERT_THRESHOLD,
                lineStyle: { type: 'dashed', color: INK.muted },
                label: { formatter: 'Ngưỡng 115', color: INK.muted, position: 'insideEndTop' },
              },
              {
                xAxis: now,
                lineStyle: { type: 'solid', color: INK.primary, width: 1 },
                label: { formatter: 'Bây giờ', color: INK.primary },
              },
            ],
          },
        },
        {
          name: 'Trạm ảo',
          type: 'line',
          data: upTo((r) => Math.round(r.virtual)),
          showSymbol: false,
          lineStyle: { width: 2, type: 'dashed', color: NEUTRAL_SERIES.strong },
          itemStyle: { color: NEUTRAL_SERIES.strong },
        },
        {
          name: 'Giờ bị gắn cờ',
          type: 'scatter',
          data: upTo((r) => (r.flagged ? r.raw : null)),
          symbolSize: 10,
          itemStyle: { color: STATUS.critical, borderColor: INK.surface, borderWidth: 2 },
          z: 5,
        },
        {
          name: 'Số thay',
          type: 'scatter',
          symbol: 'diamond',
          data: upTo((r) => (r.flagged ? Math.round(r.used) : null)),
          symbolSize: 12,
          itemStyle: { color: SERIES.orange, borderColor: INK.surface, borderWidth: 2 },
          z: 6,
        },
      ],
    }
  }, [rows, now])
  return <Chart option={option} height={300} label={`PM2.5 của ${name} theo giờ: số đo và trạm ảo`} />
}

/** What the t+1 alert sees at "now": the raw value (struck through when flagged) vs the value used. */
function AlertNow({ r }: { r: HourRow }) {
  const decision = (p: number) => (p >= 0.5 ? 'Cảnh báo' : 'Không cảnh báo')
  return (
    <Group justify="space-between" align="flex-end" wrap="wrap" gap="lg" mt="sm">
      <Stack gap={2}>
        <Text size="xs" c="dimmed">Số đo</Text>
        <Text fz={22} fw={650} td={r.flagged ? 'line-through' : undefined} c={r.flagged ? 'dimmed' : undefined}>
          {fmt(r.raw)} <Text span size="sm" c="dimmed">µg/m³</Text>
        </Text>
      </Stack>
      <Stack gap={2}>
        <Text size="xs" c="dimmed">Cảnh báo dùng</Text>
        <Text fz={22} fw={650}>
          {fmt(r.used)} <Text span size="sm" c="dimmed">{r.flagged ? 'số ước lượng' : 'số đo'}</Text>
        </Text>
      </Stack>
      <Stack gap={2}>
        <Text size="xs" c="dimmed">Giờ tới vượt 115?</Text>
        <Text fz={22} fw={650}>
          {decision(r.pUsed)} <Text span size="sm" c="dimmed">({pct(r.pUsed)})</Text>
        </Text>
      </Stack>
      {r.flagged ? <SeverityBadge s={r.severity!} /> : <Badge variant="light" color="gray" radius="sm">Không có cờ</Badge>}
    </Group>
  )
}

function NotificationCard({ n, onOpen, latest }: { n: Notification; onOpen: () => void; latest: boolean }) {
  return (
    <Paper
      withBorder
      p="sm"
      style={{ cursor: 'pointer', borderColor: latest ? SEVERITY_COLOR[n.severity] : undefined }}
      onClick={onOpen}
      role="button"
      aria-label={`Mở ${stationName(n.station)} lúc ${hourLabel(n.t)}`}
    >
      <Group justify="space-between" gap="xs">
        <Group gap={6}>
          <SeverityBadge s={n.severity} />
          {n.escalation && (
            <Badge variant="outline" color="gray" radius="sm">
              Nâng mức
            </Badge>
          )}
        </Group>
        <Text size="xs" c="dimmed">{hourLabel(n.t)}</Text>
      </Group>
      <Text size="sm" fw={600} mt={6}>
        {stationName(n.station)} · {n.detectors.map((d) => DETECTOR_LABEL[d]).join(', ')}
      </Text>
      <Text size="sm">
        Số đo{' '}
        <Text span inherit td="line-through" c="dimmed">
          {fmt(n.raw)}
        </Text>{' '}
        → dùng {fmt(n.virtual)} µg/m³
      </Text>
      <Text size="xs" c="dimmed" mt={2}>
        {n.action}
      </Text>
    </Paper>
  )
}

/** Hours when every station rose together: the guardian should stay quiet. */
function citySurgeNow(rows: Record<string, HourRow[]>, now: number) {
  if (now < 6) return false
  const ratio = STATIONS.map((s) => rows[s.id][now].raw / Math.max(1, rows[s.id][now - 6].raw))
  return ratio.every((x) => x >= 2) && STATIONS.every((s) => !rows[s.id][now].flagged)
}

export function GuardianSketch() {
  const sketch = useMemo(() => buildSketch(), [])
  const [station, setStation] = useState('A')
  // Opens on the drop at Trạm A, so the struck-through raw value shows at once.
  const [now, setNow] = useState(SCENARIOS[0].start)
  const [playing, setPlaying] = useState(false)

  useEffect(() => {
    if (!playing) return
    const id = window.setInterval(() => {
      setNow((t) => {
        if (t >= HOURS - 1) {
          setPlaying(false)
          return t
        }
        return t + 1
      })
    }, 600)
    return () => window.clearInterval(id)
  }, [playing])

  const rows = sketch.rows[station]
  const name = stationName(station)
  const issued = sketch.notifications.filter((n) => n.t <= now).reverse()
  const surge = citySurgeNow(sketch.rows, now)

  const open = (id: string, t: number) => {
    setPlaying(false)
    setStation(id)
    setNow(t)
  }

  return (
    <Stack gap="lg">
      <PageHeader
        title="Người gác dữ liệu"
        description="Máy đo lệch khỏi trạm ảo thì báo ngay, và cảnh báo dùng số ước lượng thay số hỏng."
        actions={
          <Select
            data={STATIONS.map((s) => ({ value: s.id, label: s.name }))}
            value={station}
            onChange={(v) => v && setStation(v)}
            allowDeselect={false}
            w={130}
            aria-label="Trạm"
          />
        }
      />

      <Paper withBorder p="md">
        <Group gap="sm" wrap="nowrap" align="center">
          <ActionIcon
            variant="default"
            size="lg"
            onClick={() => setPlaying((p) => !p)}
            aria-label={playing ? 'Tạm dừng' : 'Phát'}
          >
            {playing ? <IconPlayerPause size={18} /> : <IconPlayerPlay size={18} />}
          </ActionIcon>
          <Text size="sm" fw={600} className="tabular" w={120}>
            {hourLabel(now)}
          </Text>
          <Slider
            style={{ flex: 1 }}
            min={0}
            max={HOURS - 1}
            value={now}
            onChange={(v) => {
              setPlaying(false)
              setNow(v)
            }}
            label={(v) => hourLabel(v)}
            aria-label="Giờ đang xem"
          />
        </Group>
        <Group gap="xs" mt="sm" wrap="wrap">
          {SCENARIOS.map((sc) => (
            <Button
              key={sc.key}
              size="compact-xs"
              variant="subtle"
              color="gray"
              onClick={() => open(sc.station === '*' ? station : sc.station, sc.key === 'stuck' ? sc.end : sc.start)}
            >
              {sc.title}
            </Button>
          ))}
        </Group>
      </Paper>

      <Grid gap="lg">
        <Grid.Col span={{ base: 12, md: 8 }}>
          <Paper withBorder p="md">
            <Title order={3} size="h4">
              {name}
            </Title>
            <StationChart rows={rows} now={now} name={name} />
            <AlertNow r={rows[now]} />
          </Paper>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Paper withBorder p="md" h="100%">
            <Group justify="space-between" mb="sm">
              <Title order={3} size="h4">
                Thông báo
              </Title>
              <Text size="xs" c="dimmed">
                {issued.length}
              </Text>
            </Group>
            {surge && (
              <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />} mb="sm">
                Cả thành phố cùng tăng: trạm ảo tăng theo, không báo.
              </Alert>
            )}
            <ScrollArea.Autosize mah={470} type="auto" offsetScrollbars>
              <Stack gap="sm">
                {issued.length === 0 && (
                  <Text size="sm" c="dimmed">
                    Chưa có thông báo.
                  </Text>
                )}
                {issued.map((n, i) => (
                  <NotificationCard key={n.id} n={n} latest={i === 0 && n.t === now} onOpen={() => open(n.station, n.t)} />
                ))}
              </Stack>
            </ScrollArea.Autosize>
          </Paper>
        </Grid.Col>
      </Grid>

      <Accordion variant="contained">
        <Accordion.Item value="read">
          <Accordion.Control icon={<IconInfoCircle size={18} />}>Cách đọc</Accordion.Control>
          <Accordion.Panel>
            <List size="sm" spacing={6}>
              <List.Item>
                <b>Trạm ảo</b>: số trạm này lẽ ra đo được, ước từ các trạm còn lại. Số đo lệch xa, hoặc đứng yên khi trạm ảo
                thay đổi, thì bị gắn cờ.
              </List.Item>
              <List.Item>
                <b>Mức</b>: Nghiêm trọng nếu số hỏng làm đổi quyết định cảnh báo; Đáng chú ý nếu khả năng cảnh báo chênh từ
                0,2; còn lại là Theo dõi.
              </List.Item>
              <List.Item>Cả thành phố cùng tăng thì trạm ảo tăng theo, nên không bị báo.</List.Item>
            </List>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Stack>
  )
}
