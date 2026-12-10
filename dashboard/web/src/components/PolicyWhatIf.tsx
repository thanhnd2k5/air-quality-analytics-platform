import { Accordion, Box, Button, Grid, Group, Select, Stack, Table, Text, useMantineTheme } from '@mantine/core'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { fetchPolicyWhatIf, type PolicyOverviewResponse, type PolicyWhatIfResponse } from '../api/policy'
import { fmtNum, fmtSigned } from '../format'
import { INK } from '../theme'
import { Chart } from './Chart'
import { Panel } from './Panel'
import { CITY, orderPollutants, polDigits, polLabel, span, UNIT } from './PolicyShared'
import { EmptyState } from './States'

function errorText(err: unknown) {
  return err instanceof Error ? err.message : String(err)
}

/**
 * Share of the ramp (light brand step → dark brand step) from which a cell takes white text:
 * about where white and ink give the same contrast on the fill.
 */
const WHITE_TEXT_FROM = 0.75

function takeaway(data: PolicyWhatIfResponse): ReactNode {
  const c = data.selected_city
  const pol = polLabel(data.pollutant)
  const d = polDigits(data.pollutant)
  if (data.emission_year === data.weather_year) {
    return (
      <>
        Phát thải và thời tiết cùng năm {data.weather_year}: ô này là số đo thực,{' '}
        <b>
          {fmtNum(c.observed_mean, d)} {UNIT}
        </b>
        .
      </>
    )
  }
  const pct = c.delta_pct_vs_actual
  const dir =
    Math.abs(pct) < 0.5 ? 'gần như bằng nhau' : `${pct > 0 ? 'cao hơn' : 'thấp hơn'} ${fmtNum(Math.abs(pct), 1)}%`
  return (
    <>
      Nếu năm {data.weather_year} có mức phát thải như năm {data.emission_year}, {pol} trung bình toàn Bắc Kinh sẽ khoảng{' '}
      <b>
        {fmtNum(c.counterfactual_mean, d)} {UNIT}
      </b>{' '}
      thay vì {fmtNum(c.observed_mean, d)} {UNIT} đã đo ({dir}).
    </>
  )
}

function Heatmap({ data, years }: { data: PolicyWhatIfResponse; years: number[] }) {
  const brand = useMantineTheme().colors.brand
  const [lo, hi] = [brand[0], brand[7]]
  const d = polDigits(data.pollutant)
  const vals = data.matrix.map((c) => c.counterfactual_mean)
  const min = Math.min(...vals)
  const max = Math.max(...vals)

  const option = useMemo(() => {
    const isSel = (c: { emission_year: number; weather_year: number }) =>
      c.emission_year === data.emission_year && c.weather_year === data.weather_year
    // The chosen cell last, so its dark ring is drawn over its neighbours' white gaps.
    const cells = [...data.matrix].sort((a, b) => Number(isSel(a)) - Number(isSel(b)))
    const tooltip = (p: { value: [number, number, number] }) => {
      const c = data.matrix.find((m) => m.weather_year === years[p.value[0]] && m.emission_year === years[p.value[1]])
      if (!c) return ''
      return [
        `<b>Phát thải ${c.emission_year} · thời tiết ${c.weather_year}</b>`,
        `<b>${fmtNum(c.counterfactual_mean, d)}</b> ${UNIT} theo kịch bản`,
        `<b>${fmtNum(c.observed_mean, d)}</b> ${UNIT} số đo năm ${c.weather_year}`,
      ].join('<br/>')
    }
    return {
      tooltip: { formatter: tooltip },
      grid: { left: 64, right: 8, top: 8, bottom: 44 },
      xAxis: {
        type: 'category',
        data: years.map(String),
        name: 'Thời tiết năm',
        nameLocation: 'middle',
        nameGap: 28,
        axisLine: { show: false },
      },
      yAxis: {
        type: 'category',
        data: years.map(String),
        inverse: true,
        name: 'Phát thải năm',
        nameLocation: 'middle',
        nameGap: 48,
        axisLine: { show: false },
      },
      // ECharts needs a visualMap for heatmaps; hidden, the scale is drawn below the chart instead.
      visualMap: { show: false, min, max, dimension: 2, inRange: { color: [lo, hi] } },
      series: [
        {
          type: 'heatmap',
          data: cells.map((c) => {
            const t = max > min ? (c.counterfactual_mean - min) / (max - min) : 0
            const sel = isSel(c)
            return {
              value: [years.indexOf(c.weather_year), years.indexOf(c.emission_year), c.counterfactual_mean],
              itemStyle: { borderColor: sel ? INK.primary : INK.surface, borderWidth: sel ? 3 : 2 },
              label: { color: t >= WHITE_TEXT_FROM ? INK.surface : INK.primary, fontWeight: sel ? 700 : 500 },
            }
          }),
          label: { show: true, fontSize: 12, formatter: (p: { value: [number, number, number] }) => fmtNum(p.value[2], d) },
          emphasis: { itemStyle: { borderColor: INK.secondary, borderWidth: 2 } },
        },
      ],
    }
  }, [data, years, lo, hi, min, max, d])

  return (
    <Stack gap={6}>
      <Chart
        option={option}
        height={300}
        label={`Bảng 5 nhân 5: ${polLabel(data.pollutant)} trung bình toàn Bắc Kinh theo năm phát thải và năm thời tiết.`}
      />
      <Group gap={8} pl={64} wrap="nowrap">
        <Text size="xs" c="dimmed" className="tabular">
          {fmtNum(min, d)}
        </Text>
        <Box
          aria-hidden
          w={120}
          h={8}
          style={{ borderRadius: 4, background: `linear-gradient(90deg, ${lo}, ${hi})` }}
        />
        <Text size="xs" c="dimmed" className="tabular">
          {fmtNum(max, d)} {UNIT}
        </Text>
      </Group>
    </Stack>
  )
}

function StationTable({ data, stationKey }: { data: PolicyWhatIfResponse; stationKey: string }) {
  const d = polDigits(data.pollutant)
  const hours = data.pollutant === 'PM2.5'
  return (
    <Accordion variant="default" chevronPosition="left" mt="xs">
      <Accordion.Item value="table" style={{ borderBottom: 0 }}>
        <Accordion.Control px={0}>
          <Text size="sm" fw={500}>
            Từng trạm ({data.stations.length})
          </Text>
        </Accordion.Control>
        <Accordion.Panel>
          <Table.ScrollContainer minWidth={520}>
            <Table striped withTableBorder>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Trạm</Table.Th>
                  <Table.Th ta="right">Số đo {data.weather_year}</Table.Th>
                  <Table.Th ta="right">Theo kịch bản</Table.Th>
                  <Table.Th ta="right">Chênh ({UNIT})</Table.Th>
                  {hours && <Table.Th ta="right">Chênh số giờ ≥ 115</Table.Th>}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.stations.map((s) => {
                  const sel = String(s.station_key) === stationKey
                  return (
                    <Table.Tr key={s.station_key} fw={sel ? 650 : undefined} bg={sel ? 'gray.1' : undefined}>
                      <Table.Td>{s.station_name}</Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {fmtNum(s.observed_mean, d)}
                      </Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {fmtNum(s.counterfactual_mean, d)}
                      </Table.Td>
                      <Table.Td ta="right" className="tabular">
                        {fmtSigned(s.delta_vs_actual, d)}
                      </Table.Td>
                      {hours && (
                        <Table.Td ta="right" className="tabular">
                          {fmtSigned(s.delta_hours_ge_115, 0)}
                        </Table.Td>
                      )}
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

type Props = {
  overview: PolicyOverviewResponse
  pollutant: string
  stationKey: string
  stationName: string | null
  onPollutant: (p: string) => void
}

/** Emissions of year A with the weather of year B: the 5×5 grid, two year pickers, one sentence. */
export function PolicyWhatIf({ overview, pollutant, stationKey, stationName, onPollutant }: Props) {
  const { first, last } = span(overview)
  const supported = overview.whatif_pollutants.includes(pollutant)
  const [emission, setEmission] = useState(String(first))
  const [weather, setWeather] = useState(String(last))
  const [loaded, setLoaded] = useState<{ key: string; data: PolicyWhatIfResponse | null; error: string | null } | null>(
    null,
  )

  const key = `${pollutant}|${emission}|${weather}`
  useEffect(() => {
    if (!supported) return
    let alive = true
    const k = `${pollutant}|${emission}|${weather}`
    fetchPolicyWhatIf(pollutant, Number(emission), Number(weather))
      .then((data) => alive && setLoaded({ key: k, data, error: null }))
      .catch((err: unknown) => alive && setLoaded((prev) => ({ key: k, data: prev?.data ?? null, error: errorText(err) })))
    return () => {
      alive = false
    }
  }, [supported, pollutant, emission, weather])

  if (!supported) {
    const list = orderPollutants(overview.whatif_pollutants)
    return (
      <Panel>
        <EmptyState
          title={`Chưa có mô phỏng cho ${polLabel(pollutant)}`}
          description={`Phần này chỉ tính cho ${list.map(polLabel).join(', ')}.`}
        />
        <Group justify="center" pb="md">
          <Button variant="light" size="xs" onClick={() => onPollutant(list[0])}>
            Xem {polLabel(list[0])}
          </Button>
        </Group>
      </Panel>
    )
  }

  const data = loaded?.data ?? null
  const busy = loaded?.key !== key
  const yearOptions = overview.years.map((y) => ({ value: String(y), label: String(y) }))
  const station = data && stationKey !== CITY ? data.stations.find((s) => String(s.station_key) === stationKey) : null
  const d = polDigits(pollutant)

  return (
    <Panel
      title={`${polLabel(pollutant)} trung bình toàn Bắc Kinh: phát thải năm A gặp thời tiết năm B`}
      description="Hàng là năm lấy mức phát thải, cột là năm lấy thời tiết. Ô trên đường chéo là số đo thực."
      busy={busy && data != null}
    >
      {loaded?.error && !data ? (
        <EmptyState title="Không tải được mô phỏng" description={loaded.error} />
      ) : !data ? (
        <Box h={330} />
      ) : (
        <>
          <Grid gap="xl" align="flex-start">
            <Grid.Col span={{ base: 12, md: 7 }}>
              <Heatmap data={data} years={overview.years} />
            </Grid.Col>
            <Grid.Col span={{ base: 12, md: 5 }}>
              <Stack gap="md">
                <Group gap="sm" wrap="wrap">
                  <Select
                    label="Phát thải năm (A)"
                    data={yearOptions}
                    value={emission}
                    onChange={(v) => v && setEmission(v)}
                    allowDeselect={false}
                    w={150}
                  />
                  <Select
                    label="Thời tiết năm (B)"
                    data={yearOptions}
                    value={weather}
                    onChange={(v) => v && setWeather(v)}
                    allowDeselect={false}
                    w={150}
                  />
                </Group>
                <Text fz="md" lh={1.55} c={INK.primary}>
                  {takeaway(data)}
                </Text>
                {data.pollutant === 'PM2.5' && data.emission_year !== data.weather_year && (
                  <Text size="sm" c="dimmed" className="tabular">
                    Số giờ-trạm có PM2.5 từ 115 {UNIT} trở lên: {fmtNum(data.selected_city.observed_hours_ge_115, 0)} đã đo
                    → {fmtNum(data.selected_city.counterfactual_hours_ge_115, 0)} theo kịch bản.
                  </Text>
                )}
                {station && stationName && data.emission_year !== data.weather_year && (
                  <Text size="sm" c="dimmed">
                    Riêng trạm {stationName}: {fmtNum(station.counterfactual_mean, d)} thay vì{' '}
                    {fmtNum(station.observed_mean, d)} {UNIT}.
                  </Text>
                )}
              </Stack>
            </Grid.Col>
          </Grid>
          <StationTable data={data} stationKey={stationKey} />
        </>
      )}
    </Panel>
  )
}
