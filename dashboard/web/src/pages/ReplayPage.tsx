import {
  Alert,
  Grid,
  Group,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  Text,
  Title,
} from '@mantine/core'
import ReactECharts from 'echarts-for-react'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { AlertNow, GuardianFeed, GuardianStationChart, SimLabel } from '../components/Guardian'
import { toIso, useGuardianWindow } from '../components/guardianShared'
import { ReplayAdvice } from '../components/ReplayAdvice'
import { INK, STATUS } from '../theme'

type Counts = {
  n: number
  tp: number
  fp: number
  fn: number
  tn: number
  f1: number | null
}

type Batch = {
  watermark: string
  n_issued: number
  n_alerts: number
  n_stations: number
  n_waiting: number
  n_scored: number
  model: Counts
  persistence: Counts
}

type ReplayRow = {
  station_key: number
  station_name: string
  origin_time: string
  target_time: string
  issued_watermark: string
  model_version: string
  probability: number
  alert: boolean
  persistence_alert: boolean
  origin_pm25: number
  origin_pm10: number | null
  origin_co: number | null
  source_file: string
  y_true: number | null
  suspect_spatiotemporal: boolean | null
  scored_watermark: string | null
}

type ReplayFile = {
  label: string
  task: string
  window: { start: string; end: string }
  batch_hours: number
  model_version: string
  probability_cutoff: number
  model_path: string
  source_matrix: string
  batches: Batch[]
  rows: ReplayRow[]
}

function stamp(value: string) {
  return value.replace('T', ' ').slice(0, 19)
}

function viewAt(rows: ReplayRow[], watermark: string): Array<ReplayRow & { status: 'waiting' | 'scored' }> {
  return rows
    .filter((row) => row.issued_watermark <= watermark)
    .map((row) => {
      const scored = row.scored_watermark != null && row.scored_watermark <= watermark
      if (!scored) {
        return { ...row, y_true: null, suspect_spatiotemporal: null, status: 'waiting' as const }
      }
      return { ...row, status: 'scored' as const }
    })
}

/** Every hour of the window, 'YYYY-MM-DD HH:00:00'. */
function windowHours(start: string, end: string): string[] {
  const out: string[] = []
  const t = new Date(`${start.replace(' ', 'T')}Z`)
  const stop = new Date(`${end.replace(' ', 'T')}Z`)
  while (t <= stop) {
    out.push(t.toISOString().slice(0, 19).replace('T', ' '))
    t.setUTCHours(t.getUTCHours() + 1)
  }
  return out
}

const FLAGGED = 'Đầu vào nghi hỏng'

function pct(value: number | null) {
  return value == null ? '—' : `${(value * 100).toFixed(1)}%`
}

export function ReplayPage() {
  const [data, setData] = useState<ReplayFile | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [hour, setHour] = useState<string | null>(null)
  const [station, setStation] = useState<string | null>(null)
  const [params] = useSearchParams()
  const [sim, setSim] = useState(params.get('mophong') === '1')

  useEffect(() => {
    fetch('/replay/replay.json')
      .then((response) => {
        if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
        return response.json() as Promise<ReplayFile>
      })
      .then((payload) => {
        setData(payload)
        const last = payload.batches[payload.batches.length - 1]
        // ?moc=2016-12-20 15:00&tram=Wanshouxigong opens a given hour (demo link); &mophong=1 turns the simulation on
        const moc = params.get('moc')
        const picked = moc ? windowHours(payload.window.start, payload.window.end).find((h) => h.startsWith(moc)) : undefined
        setHour(picked ?? last?.watermark ?? null)
        const tram = params.get('tram')
        const named = tram ? payload.rows.find((row) => row.station_name === tram) : undefined
        setStation(named?.station_name ?? payload.rows[0]?.station_name ?? null)
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Không đọc được phát lại'))
  }, [params])

  const hours = useMemo(() => (data ? windowHours(data.window.start, data.window.end) : []), [data])
  // The replay issues alerts in 6-hour batches; at any hour the latest batch already issued is shown.
  const watermark = useMemo(
    () => (data && hour ? (data.batches.filter((b) => b.watermark <= hour).at(-1)?.watermark ?? null) : null),
    [data, hour],
  )

  // H1 causal flags (real data) for the chart, and the guardian view (real or simulated).
  const real = useGuardianWindow('real')
  const guardian = useGuardianWindow(sim ? 'simulation' : 'real')
  const realSeries = real.data?.stations.find((s) => s.station_name === station)?.series ?? null
  const flagByHour = useMemo(() => {
    if (!real.data || !realSeries) return null
    return new Set(real.data.hours.filter((_, k) => realSeries.alarm[k]).map((h) => h.replace('T', ' ')))
  }, [real.data, realSeries])
  const gStation = guardian.data?.stations.find((s) => s.station_name === station) ?? null
  const gIndex = guardian.data && hour ? guardian.data.hours.indexOf(toIso(hour)) : -1

  const batch = data?.batches.find((item) => item.watermark === watermark) ?? null
  const visible = useMemo(
    () => (data && watermark ? viewAt(data.rows, watermark) : []),
    [data, watermark],
  )
  const stationRows = useMemo(() => visible.filter((row) => row.station_name === station), [visible, station])
  const selected = stationRows
    .filter((row) => row.issued_watermark === watermark && row.alert)
    .sort((a, b) => a.origin_time.localeCompare(b.origin_time))
    .at(-1)

  const chart = useMemo(() => {
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, data: ['Xác suất cảnh báo', 'PM2.5 giờ tới (đã tới)', FLAGGED] },
      grid: { left: 48, right: 48, top: 32, bottom: 64 },
      xAxis: { type: 'category', data: stationRows.map((row) => row.origin_time.slice(5, 16)) },
      yAxis: [
        { type: 'value', min: 0, max: 1, name: 'Xác suất' },
        { type: 'value', name: 'µg/m³' },
      ],
      series: [
        {
          name: 'Xác suất cảnh báo',
          type: 'line',
          data: stationRows.map((row) => Number(row.probability.toFixed(3))),
          showSymbol: false,
        },
        {
          name: 'PM2.5 giờ tới (đã tới)',
          type: 'line',
          yAxisIndex: 1,
          data: stationRows.map((row) => (row.status === 'scored' ? row.y_true : null)),
          showSymbol: false,
        },
        {
          // the reading the alert was issued from, when the monitor flagged it at that hour
          name: FLAGGED,
          type: 'scatter',
          yAxisIndex: 1,
          data: stationRows.map((row) => (flagByHour?.has(row.origin_time) ? row.origin_pm25 : '-')),
          symbolSize: 10,
          color: STATUS.critical,
          itemStyle: { borderColor: INK.surface, borderWidth: 2 },
          z: 4,
        },
      ],
    }
  }, [stationRows, flagByHour])

  if (error) {
    return (
      <Alert color="red" title="Không mở được phát lại">
        {error}
      </Alert>
    )
  }
  if (!data || !hour) {
    return <Text>Đang đọc phát lại…</Text>
  }

  return (
    <Stack gap="md">
      <Alert color="orange" title={data.label}>
        Đây là phát lại 18–21/12/2016 theo từng mốc dữ liệu, không phải quan trắc trực tiếp. Mô hình khóa phát cảnh báo
        cho giờ tới. Số đo thật chỉ hiện sau khi mốc dữ liệu đã đi qua giờ đó.
      </Alert>
      <div>
        <Title order={2}>Phát lại cảnh báo</Title>
        <Text size="sm" c="dimmed">
          Chọn giờ đang xem và trạm.
        </Text>
      </div>

      <Group align="flex-end">
        <Select
          label="Giờ đang xem"
          data={hours.map((h) => ({ value: h, label: stamp(h).slice(0, 16) }))}
          value={hour}
          onChange={setHour}
          allowDeselect={false}
          searchable
          w={200}
        />
        <Select
          label="Trạm"
          data={[...new Set(data.rows.map((row) => row.station_name))].sort().map((name) => ({
            value: name,
            label: name,
          }))}
          value={station}
          onChange={setStation}
          allowDeselect={false}
          w={200}
        />
        <Switch
          label="Kịch bản mô phỏng"
          checked={sim}
          onChange={(e) => setSim(e.currentTarget.checked)}
          mb={6}
        />
        <Text size="xs" c="dimmed" mb={8}>
          Lô cảnh báo gần nhất: {watermark ? stamp(watermark).slice(0, 16) : 'chưa có'}
        </Text>
      </Group>

      {station && <ReplayAdvice station={station} hour={hour} />}

      <SimpleGrid cols={{ base: 2, md: 4 }}>
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed">Trạm có đủ dữ liệu</Text>
          <Text fw={700} size="xl">{batch?.n_stations ?? '—'}</Text>
        </Paper>
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed">Cảnh báo mới</Text>
          <Text fw={700} size="xl">{batch?.n_alerts ?? '—'}</Text>
        </Paper>
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed">Đang chờ giờ tới</Text>
          <Text fw={700} size="xl">{batch?.n_waiting ?? '—'}</Text>
        </Paper>
        <Paper withBorder p="md">
          <Text size="xs" c="dimmed">F1 mô hình / giờ trước</Text>
          <Text fw={700} size="xl">
            {batch ? `${pct(batch.model.f1)} / ${pct(batch.persistence.f1)}` : '—'}
          </Text>
        </Paper>
      </SimpleGrid>

      <Grid gap="md">
        <Grid.Col span={{ base: 12, md: 8 }}>
          <Stack gap="md">
            <Paper withBorder p="md">
              <Text fw={600} mb="xs">{station} — xác suất lúc phát, và PM2.5 giờ tới chỉ khi đã tới</Text>
              <ReactECharts option={chart} style={{ height: 260 }} />
            </Paper>
            {gStation && gIndex >= 0 && (
              <Paper withBorder p="md">
                <Group justify="space-between" mb="xs">
                  <Text fw={600}>
                    {station} — số đo và trạm ảo tới {stamp(hour).slice(11, 16)}
                  </Text>
                  {guardian.data?.simulated && <SimLabel label={guardian.data.label} />}
                </Group>
                <GuardianStationChart s={gStation.series} hours={guardian.data!.hours} i={gIndex} name={station ?? ''} />
                <AlertNow s={gStation.series} i={gIndex} />
              </Paper>
            )}
          </Stack>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Paper withBorder p="md" h="100%">
            <Title order={3} size="h4" mb="sm">
              Người gác
            </Title>
            {guardian.loading ? (
              <Text size="sm" c="dimmed">Đang đọc…</Text>
            ) : guardian.error || !guardian.data ? (
              <Text size="sm" c="dimmed">Không đọc được /api/quality/guardian.</Text>
            ) : (
              <GuardianFeed
                data={guardian.data}
                hour={toIso(hour)}
                maxHeight={560}
                onOpen={(name, h) => {
                  setStation(name)
                  setHour(h.replace('T', ' '))
                }}
              />
            )}
          </Paper>
        </Grid.Col>
      </Grid>

      {selected ? (
        <Paper withBorder p="md">
          <Text fw={600} mb="xs">
            {selected.station_name} · phát lúc {stamp(selected.origin_time)}
          </Text>
          <Stack gap={4}>
            <Text size="sm">Giờ cần dự báo: {stamp(selected.target_time)}</Text>
            <Text size="sm">PM2.5 lúc phát: {selected.origin_pm25.toFixed(0)} µg/m³</Text>
            <Text size="sm">
              Cách lấy nguyên giờ trước: {selected.persistence_alert ? 'có cảnh báo' : 'không cảnh báo'}
            </Text>
            {selected.status === 'waiting' ? (
              <Text size="sm">Giờ cần dự báo chưa tới mốc đang xem, nên chưa có số đo thật.</Text>
            ) : (
              <Text size="sm">Số đo thật của giờ đó: {selected.y_true?.toFixed(0)} µg/m³</Text>
            )}
          </Stack>
        </Paper>
      ) : (
        <Paper withBorder p="md">
          <Text size="sm">Mốc này không phát cảnh báo mới cho {station}.</Text>
        </Paper>
      )}
    </Stack>
  )
}
