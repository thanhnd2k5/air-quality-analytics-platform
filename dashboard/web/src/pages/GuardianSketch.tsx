// SKETCH ONLY: "Người gác dữ liệu" flow on simulated numbers, for the team to review the layout
// (plan step 0). Not in the sidebar; route /phac-thao-nguoi-gac. Remove or hide once the real
// flow (steps B → C → D → A) is wired to artifacts.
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
  Table,
  Text,
  Title,
} from '@mantine/core'
import { IconAlertTriangle, IconCheck, IconInfoCircle, IconPlayerPause, IconPlayerPlay, IconX } from '@tabler/icons-react'
import { useEffect, useMemo, useState } from 'react'
import { Chart } from '../components/Chart'
import { PageHeader } from '../components/PageHeader'
import { INK, NEUTRAL_SERIES, SERIES, STATUS } from '../theme'
import {
  ALERT_THRESHOLD,
  buildSketch,
  HOURS,
  hourLabel,
  SCENARIOS,
  scenarioOutcome,
  SEVERITY_LABEL,
  SEVERITY_RULE,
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

function SketchBanner() {
  return (
    <Alert
      color="yellow"
      variant="light"
      icon={<IconAlertTriangle size={18} />}
      title="Bản phác thảo – số giả lập"
      styles={{ title: { fontSize: 15 } }}
    >
      Mọi con số trên trang này do máy tạo ra (4 trạm giả, 3 ngày) để nhóm duyệt bố cục luồng "Người gác". Trạm ảo,
      bộ phát hiện và mô hình cảnh báo ở đây là bản đơn giản hoá, <b>không</b> phải H1 đã đóng băng; không đọc hay ghi
      gì vào artifacts.
    </Alert>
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
      xAxis: {
        type: 'category',
        data: rows.map((r) => shortHour(r.t)),
        axisLabel: { interval: 5 },
      },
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
              { yAxis: ALERT_THRESHOLD, lineStyle: { type: 'dashed', color: INK.muted }, label: { formatter: 'Ngưỡng 115', color: INK.muted, position: 'insideEndTop' } },
              { xAxis: now, lineStyle: { type: 'solid', color: INK.primary, width: 1 }, label: { formatter: 'Bây giờ', color: INK.primary } },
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
  return <Chart option={option} height={320} label={`PM2.5 của ${name} theo giờ, số đo và trạm ảo (số giả lập)`} />
}

/** What the t+1 alert sees at "now": the raw value (struck through when flagged) vs the value used. */
function AlertNow({ r }: { r: HourRow }) {
  const decision = (p: number) => (p >= 0.5 ? 'Cảnh báo' : 'Không cảnh báo')
  return (
    <Paper withBorder p="md">
      <Group justify="space-between" mb="xs">
        <Text fw={600}>Cảnh báo giờ tới · {hourLabel(r.t)}</Text>
        {r.flagged ? <SeverityBadge s={r.severity!} /> : <Badge variant="light" color="gray" radius="sm">Không có cờ</Badge>}
      </Group>
      <Grid>
        <Grid.Col span={6}>
          <Text size="xs" c="dimmed">Nếu tin số đo</Text>
          <Text fz={24} fw={650} td={r.flagged ? 'line-through' : undefined} c={r.flagged ? 'dimmed' : undefined}>
            {fmt(r.raw)} <Text span size="sm" c="dimmed">µg/m³</Text>
          </Text>
          <Text size="sm" c={r.flagged ? 'dimmed' : undefined}>
            khả năng vượt 115: {pct(r.pRaw)} → {decision(r.pRaw)}
          </Text>
        </Grid.Col>
        <Grid.Col span={6}>
          <Text size="xs" c="dimmed">Người gác cho cảnh báo dùng</Text>
          <Text fz={24} fw={650}>
            {fmt(r.used)} <Text span size="sm" c="dimmed">µg/m³ {r.flagged ? '(số ước lượng)' : '(số đo)'}</Text>
          </Text>
          <Text size="sm">
            khả năng vượt 115: {pct(r.pUsed)} → <b>{decision(r.pUsed)}</b>
          </Text>
        </Grid.Col>
      </Grid>
    </Paper>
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
      aria-label={`Mở ${STATIONS.find((s) => s.id === n.station)!.name} lúc ${hourLabel(n.t)}`}
    >
      <Group justify="space-between" gap="xs" mb={4}>
        <Group gap={6}>
          <SeverityBadge s={n.severity} />
          {n.escalation && <Badge variant="outline" color="gray" radius="sm">Nâng mức</Badge>}
        </Group>
        <Text size="xs" c="dimmed">{hourLabel(n.t)}</Text>
      </Group>
      <Text size="sm">{n.text}</Text>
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
  // Opens on the drop at Trạm A (Ngày 2 10:00), so the struck-through raw value shows at once.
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
  const name = STATIONS.find((s) => s.id === station)!.name
  const issued = sketch.notifications.filter((n) => n.t <= now).reverse()
  const surge = citySurgeNow(sketch.rows, now)
  const outcomes = SCENARIOS.map((sc) => ({ sc, out: scenarioOutcome(sketch, sc) }))
  const counts = (['critical', 'notable', 'watch'] as Severity[]).map((s) => ({
    s,
    n: sketch.notifications.filter((x) => x.severity === s && !x.escalation).length,
    up: sketch.notifications.filter((x) => x.severity === s && x.escalation).length,
  }))

  const open = (id: string, t: number) => {
    setPlaying(false)
    setStation(id)
    setNow(t)
  }

  return (
    <Stack gap="lg">
      <SketchBanner />
      <PageHeader
        title="Người gác dữ liệu (phác thảo)"
        description="Mỗi giờ, so số đo từng trạm với trạm ảo; máy nghi hỏng thì báo ngay, xếp mức nghiêm trọng, và cho cảnh báo dùng số ước lượng thay số hỏng."
      />

      <Paper withBorder p="md">
        <Group gap="md" align="flex-end" wrap="wrap">
          <Select
            label="Trạm"
            data={STATIONS.map((s) => ({ value: s.id, label: s.name }))}
            value={station}
            onChange={(v) => v && setStation(v)}
            allowDeselect={false}
            w={140}
          />
          <Stack gap={4} style={{ flex: 1, minWidth: 280 }}>
            <Text size="sm" fw={500}>
              Phát lại: <span className="tabular">{hourLabel(now)}</span>
            </Text>
            <Group gap="sm" wrap="nowrap">
              <ActionIcon
                variant="default"
                size="lg"
                onClick={() => setPlaying((p) => !p)}
                aria-label={playing ? 'Tạm dừng' : 'Phát'}
              >
                {playing ? <IconPlayerPause size={18} /> : <IconPlayerPlay size={18} />}
              </ActionIcon>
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
                marks={[0, 24, 48].map((v) => ({ value: v, label: `Ngày ${v / 24 + 1}` }))}
                aria-label="Giờ đang xem"
              />
            </Group>
          </Stack>
        </Group>
        <Group gap="xs" mt="lg" wrap="wrap">
          <Text size="sm" c="dimmed">Tới tình huống:</Text>
          {SCENARIOS.map((sc) => (
            <Button
              key={sc.key}
              size="compact-sm"
              variant="default"
              onClick={() => open(sc.station === '*' ? station : sc.station, sc.key === 'stuck' ? sc.end : sc.start)}
            >
              {sc.title}
            </Button>
          ))}
        </Group>
      </Paper>

      <Grid gap="lg">
        <Grid.Col span={{ base: 12, md: 8 }}>
          <Stack gap="lg">
            <Paper withBorder p="md">
              <Title order={3} size="h4">PM2.5 của {name}: số đo và trạm ảo (số giả lập)</Title>
              <Text size="sm" c="dimmed" mb="xs">
                Trạm ảo ước PM2.5 của trạm này từ 3 trạm còn lại, không đọc chính nó. Chấm đỏ: giờ bị gắn cờ; hình thoi cam:
                số thay mà cảnh báo dùng.
              </Text>
              <StationChart rows={rows} now={now} name={name} />
            </Paper>
            <AlertNow r={rows[now]} />
          </Stack>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Paper withBorder p="md" h="100%">
            <Group justify="space-between" mb="xs">
              <Title order={3} size="h4">Người gác</Title>
              <Text size="xs" c="dimmed">{issued.length} thông báo tới {hourLabel(now)}</Text>
            </Group>
            {surge && (
              <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />} mb="sm">
                Cả 4 trạm cùng tăng mạnh trong 6 giờ qua; trạm ảo tăng theo nên không trạm nào bị báo.
              </Alert>
            )}
            <ScrollArea.Autosize mah={560} type="auto" offsetScrollbars>
              <Stack gap="sm">
                {issued.length === 0 && <Text size="sm" c="dimmed">Chưa có thông báo nào.</Text>}
                {issued.map((n, i) => (
                  <NotificationCard key={n.id} n={n} latest={i === 0 && n.t === now} onOpen={() => open(n.station, n.t)} />
                ))}
              </Stack>
            </ScrollArea.Autosize>
          </Paper>
        </Grid.Col>
      </Grid>

      <Grid gap="lg">
        <Grid.Col span={{ base: 12, md: 8 }}>
          <Paper withBorder p="md">
            <Title order={3} size="h4" mb="xs">Tình huống có sẵn trong số giả lập</Title>
            <Table verticalSpacing="xs" fz="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Tình huống</Table.Th>
                  <Table.Th>Mong đợi</Table.Th>
                  <Table.Th>Người gác</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {outcomes.map(({ sc, out }) => (
                  <Table.Tr key={sc.key}>
                    <Table.Td>
                      <Text size="sm" fw={500}>{sc.title}</Text>
                      <Text size="xs" c="dimmed">
                        {sc.station === '*' ? 'Cả 4 trạm' : STATIONS.find((s) => s.id === sc.station)!.name} ·{' '}
                        {hourLabel(sc.start)}
                        {sc.end > sc.start ? ` → ${hourLabel(sc.end)}` : ''}
                      </Text>
                    </Table.Td>
                    <Table.Td>{sc.expectText}</Table.Td>
                    <Table.Td>
                      <Group gap={6} wrap="nowrap">
                        {out.ok ? (
                          <IconCheck size={16} color={STATUS.good} aria-hidden />
                        ) : (
                          <IconX size={16} color={STATUS.critical} aria-hidden />
                        )}
                        <Text size="sm">
                          {out.ok ? 'Đúng' : 'Sai'}:{' '}
                          {out.flagged
                            ? `báo lúc ${hourLabel(out.firstHit!)}${out.flaggedHours > 1 ? ` (${out.flaggedHours} giờ có cờ)` : ''}`
                            : 'không báo'}
                        </Text>
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Paper>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Paper withBorder p="md" h="100%">
            <Title order={3} size="h4" mb="xs">Số thông báo theo mức</Title>
            <Stack gap="xs">
              {counts.map(({ s, n, up }) => (
                <Group key={s} justify="space-between">
                  <Stack gap={0}>
                    <SeverityBadge s={s} />
                    <Text size="xs" c="dimmed" mt={2}>{SEVERITY_RULE[s]}</Text>
                  </Stack>
                  <Text fw={600} className="tabular">
                    {n}
                    {up > 0 && <Text span size="xs" c="dimmed" fw={400}> + {up} nâng mức</Text>}
                  </Text>
                </Group>
              ))}
            </Stack>
          </Paper>
        </Grid.Col>
      </Grid>

      <Accordion variant="contained">
        <Accordion.Item value="read">
          <Accordion.Control icon={<IconInfoCircle size={18} />}>Cách đọc</Accordion.Control>
          <Accordion.Panel>
            <List size="sm" spacing={6}>
              <List.Item>
                <b>Trạm ảo</b>: số PM2.5 mà trạm này "lẽ ra" đo được, ước từ các trạm còn lại. Số đo lệch xa trạm ảo, hoặc
                đứng yên trong khi trạm ảo thay đổi, thì bị gắn cờ.
              </List.Item>
              <List.Item>
                <b>Mức nghiêm trọng</b> đo bằng tác động lên cảnh báo giờ tới: Nghiêm trọng nếu dùng số đo hay số ước lượng
                cho ra quyết định cảnh báo khác nhau; Đáng chú ý nếu khả năng cảnh báo chênh từ 0,2; còn lại là Theo dõi.
              </List.Item>
              <List.Item>
                Mỗi đợt cờ sinh một thông báo lúc bắt đầu; nếu mức tăng lên giữa chừng thì có thêm thông báo "Nâng mức".
                Kẹt số chỉ phát hiện được sau 6 giờ đứng yên.
              </List.Item>
              <List.Item>
                Khi cả thành phố cùng tăng, trạm ảo tăng theo nên không trạm nào bị báo: người gác chỉ báo máy lệch khỏi các
                trạm khác, không báo ô nhiễm.
              </List.Item>
              <List.Item>
                Bản thật sẽ dùng 12 trạm của Bắc Kinh, trạm ảo và ngưỡng đã đóng băng của H1, mô hình cảnh báo cũ, và
                ca Wanshouxigong ngày 20/12/2016 trên trang Phát lại.
              </List.Item>
            </List>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Stack>
  )
}
