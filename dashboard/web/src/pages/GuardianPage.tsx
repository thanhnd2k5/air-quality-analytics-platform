// Người gác dữ liệu on the real 18-21/12/2016 window (or the seeded simulation), hour by hour.
// Route /nguoi-gac. Numbers: /api/quality/guardian/window (scripts/run_guardian.py).
import { ActionIcon, Grid, Group, Paper, Select, Slider, Stack, Switch, Text, Title } from '@mantine/core'
import { IconPlayerPause, IconPlayerPlay } from '@tabler/icons-react'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { AlertNow, GuardianFeed, GuardianStationChart, SimLabel } from '../components/Guardian'
import { hourShort, useGuardianWindow } from '../components/guardianShared'
import { PageHeader } from '../components/PageHeader'
import { Recommendations } from '../components/Recommendations'
import { ErrorAlert, LoadingBlock } from '../components/States'

const START_HOUR = '2016-12-20T15:00:00'

export function GuardianPage() {
  const [params] = useSearchParams()
  const [sim, setSim] = useState(params.get('mophong') === '1')
  const [station, setStation] = useState(params.get('tram') ?? 'Wanshouxigong')
  const [now, setNow] = useState<number | null>(null)
  const [playing, setPlaying] = useState(false)
  const { data, error, loading } = useGuardianWindow(sim ? 'simulation' : 'real')

  const n = data?.hours.length ?? 0
  const i = now ?? (data ? Math.max(0, data.hours.indexOf(START_HOUR)) : 0)

  useEffect(() => {
    if (!playing || n === 0) return
    const id = window.setInterval(() => {
      setNow((t) => {
        const cur = t ?? 0
        if (cur >= n - 1) {
          setPlaying(false)
          return cur
        }
        return cur + 1
      })
    }, 600)
    return () => window.clearInterval(id)
  }, [playing, n])

  const st = data?.stations.find((s) => s.station_name === station) ?? data?.stations[0] ?? null

  const open = (name: string, hour: string) => {
    setPlaying(false)
    setStation(name)
    if (data) setNow(Math.max(0, data.hours.indexOf(hour)))
  }

  return (
    <Stack gap="lg">
      <PageHeader
        title="Người gác dữ liệu"
        description="Máy đo lệch khỏi trạm ảo thì báo ngay, và cảnh báo dùng số ước lượng thay số hỏng. 18–21/12/2016."
        actions={
          <Group gap="md">
            <Switch label="Kịch bản mô phỏng" checked={sim} onChange={(e) => setSim(e.currentTarget.checked)} />
            <Select
              data={(data?.stations ?? []).map((s) => s.station_name)}
              value={st?.station_name ?? null}
              onChange={(v) => v && setStation(v)}
              allowDeselect={false}
              w={170}
              aria-label="Trạm"
            />
          </Group>
        }
      />
      {loading ? (
        <LoadingBlock />
      ) : error || !data || !st ? (
        <ErrorAlert title="Không đọc được người gác" message={error ?? 'Chưa có dữ liệu: chạy scripts/run_guardian.py'} />
      ) : (
        <>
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
              <Text size="sm" fw={600} className="tabular" w={110}>
                {hourShort(data.hours[i])}
              </Text>
              <Slider
                style={{ flex: 1 }}
                min={0}
                max={n - 1}
                value={i}
                onChange={(v) => {
                  setPlaying(false)
                  setNow(v)
                }}
                label={(v) => hourShort(data.hours[v])}
                aria-label="Giờ đang xem"
              />
            </Group>
          </Paper>
          <Grid gap="lg">
            <Grid.Col span={{ base: 12, md: 8 }}>
              <Paper withBorder p="md">
                <Group justify="space-between">
                  <Title order={3} size="h4">
                    {st.station_name}
                  </Title>
                  {data.simulated && <SimLabel label={data.label} />}
                </Group>
                <GuardianStationChart s={st.series} hours={data.hours} i={i} name={st.station_name} height={300} />
                <AlertNow s={st.series} i={i} />
              </Paper>
            </Grid.Col>
            <Grid.Col span={{ base: 12, md: 4 }}>
              <Paper withBorder p="md" h="100%">
                <Title order={3} size="h4" mb="sm">
                  Thông báo
                </Title>
                <GuardianFeed data={data} hour={data.hours[i]} onOpen={open} maxHeight={470} />
              </Paper>
            </Grid.Col>
          </Grid>
        </>
      )}
      <Recommendations page="nguoi-gac" />
    </Stack>
  )
}
