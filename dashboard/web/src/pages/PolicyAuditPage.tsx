import { Alert, Badge, Box, Group, Paper, SegmentedControl, Select, SimpleGrid, Stack, Table, Text } from '@mantine/core'
import { IconInfoCircle } from '@tabler/icons-react'
import { useEffect, useMemo, useState } from 'react'
import {
  fetchPolicyOverview,
  fetchPolicyStations,
  fetchPolicyTrends,
  fetchPolicyWhatIf,
  type AnnualAuditPoint,
  type MonthlyTrendPoint,
  type PolicyOverviewResponse,
  type PolicyStationsResponse,
  type PolicyTrendsResponse,
  type PolicyWhatIfResponse,
  type PollutantScorecardItem,
  type StationAuditRow,
} from '../api/policy'
import { fetchStations, type Station } from '../api/stations'
import { Chart } from '../components/Chart'
import { Metric } from '../components/Metric'
import { PageHeader } from '../components/PageHeader'
import { FilterBar, Panel } from '../components/Panel'
import { ErrorAlert, LoadingBlock } from '../components/States'
import { fmtNum, fmtSigned } from '../format'
import { INK, NEUTRAL_SERIES, SERIES, STATUS } from '../theme'

const POLLUTANT_META: Record<string, { label: string; unit: string; digits: number; note: string }> = {
  'PM2.5': { label: 'PM2.5', unit: 'µg/m³', digits: 1, note: 'Bụi mịn tổng hợp' },
  SO2: { label: 'SO₂', unit: 'µg/m³', digits: 1, note: 'Gắn chặt đốt than & công nghiệp' },
  PM10: { label: 'PM10', unit: 'µg/m³', digits: 1, note: 'Bụi thô & bão cát' },
  CO: { label: 'CO', unit: 'µg/m³', digits: 0, note: 'Đốt cháy nhiên liệu sơ cấp' },
  NO2: { label: 'NO₂', unit: 'µg/m³', digits: 1, note: 'Gắn mạnh giao thông đô thị' },
  O3: { label: 'O₃', unit: 'µg/m³', digits: 1, note: 'Khí quang hóa thứ cấp' },
}

function unitOf(pol: string) {
  return POLLUTANT_META[pol]?.unit ?? 'µg/m³'
}

function digitsOf(pol: string) {
  return POLLUTANT_META[pol]?.digits ?? 1
}

function scorecardOption(items: PollutantScorecardItem[]) {
  const names = items.map((i) => POLLUTANT_META[i.pollutant]?.label ?? i.pollutant)
  return {
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'shadow' as const },
      formatter: (params: { dataIndex: number }[]) => {
        const item = items[params[0]?.dataIndex ?? 0]
        if (!item) return ''
        return [
          `<b>${POLLUTANT_META[item.pollutant]?.label ?? item.pollutant}</b> (${POLLUTANT_META[item.pollutant]?.note ?? ''})`,
          `Thực đo (2013 → 2017): <b>${fmtSigned(item.obs_pct_change_2013_2017, 1)}%</b>`,
          `Cố định thời tiết (nhóm): <b>${fmtSigned(item.norm_pct_change_2013_2017, 1)}%</b>`,
          `Mốc Vu et al. (2019): <b>${fmtSigned(item.vu_2019_pct_change, 0)}%</b>`,
          `Theil-Sen: <b>${fmtSigned(item.theil_sen_slope_per_year, 2)} µg/m³/năm</b>`,
        ].join('<br/>')
      },
    },
    legend: { top: 0 },
    grid: { left: 10, right: 20, top: 44, bottom: 8, containLabel: true },
    xAxis: { type: 'category' as const, data: names },
    yAxis: {
      type: 'value' as const,
      name: '% thay đổi (2013 → 2017)',
      axisLabel: { formatter: (v: number) => `${v}%` },
    },
    series: [
      {
        name: 'Thực đo (chưa khử thời tiết)',
        type: 'bar',
        data: items.map((i) => Number(i.obs_pct_change_2013_2017.toFixed(1))),
        itemStyle: { color: NEUTRAL_SERIES.soft, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: 'Đã cố định thời tiết (nhóm)',
        type: 'bar',
        data: items.map((i) => Number(i.norm_pct_change_2013_2017.toFixed(1))),
        itemStyle: { color: SERIES.blue, borderRadius: [4, 4, 0, 0] },
      },
      {
        name: 'Mốc bài báo Vu et al. (2019)',
        type: 'bar',
        data: items.map((i) => Number(i.vu_2019_pct_change.toFixed(1))),
        itemStyle: { color: SERIES.aqua, borderRadius: [4, 4, 0, 0] },
      },
    ],
  }
}

function monthlyTrendOption(monthly: MonthlyTrendPoint[], pollutant: string) {
  const labels = monthly.map((m) => m.label)
  const d = digitsOf(pollutant)
  return {
    tooltip: {
      trigger: 'axis' as const,
      formatter: (params: { dataIndex: number }[]) => {
        const p = monthly[params[0]?.dataIndex ?? 0]
        if (!p) return ''
        return [
          `<b>Tháng ${String(p.month).padStart(2, '0')}/${p.year}</b>`,
          `Thực đo: <b>${fmtNum(p.observed, d)} ${unitOf(pollutant)}</b>`,
          `Cố định thời tiết (±14 ngày): <b>${fmtNum(p.norm_seasonal, d)}</b> [${fmtNum(p.norm_ci95_low, d)} – ${fmtNum(p.norm_ci95_high, d)}]`,
          `Xu hướng phẳng 60 tháng: <b>${fmtNum(p.norm_full, d)}</b>`,
          `Đóng góp thời tiết (Δ): <b>${fmtSigned(p.met_anomaly, d)} ${unitOf(pollutant)}</b>`,
        ].join('<br/>')
      },
    },
    legend: { top: 0 },
    grid: { left: 12, right: 20, top: 48, bottom: 24, containLabel: true },
    xAxis: { type: 'category' as const, data: labels, boundaryGap: false },
    yAxis: { type: 'value' as const, name: unitOf(pollutant) },
    series: [
      {
        name: 'Thực đo hàng tháng',
        type: 'line',
        data: monthly.map((m) => Number(m.observed.toFixed(2))),
        showSymbol: false,
        lineStyle: { color: NEUTRAL_SERIES.soft, width: 1.5 },
        itemStyle: { color: NEUTRAL_SERIES.soft },
      },
      {
        name: 'Cố định thời tiết (±14 ngày)',
        type: 'line',
        data: monthly.map((m) => Number(m.norm_seasonal.toFixed(2))),
        showSymbol: false,
        lineStyle: { color: SERIES.blue, width: 2.2 },
        itemStyle: { color: SERIES.blue },
      },
      {
        name: 'Xu hướng phẳng 60 tháng (khử mùa & thời tiết)',
        type: 'line',
        data: monthly.map((m) => Number(m.norm_full.toFixed(2))),
        showSymbol: false,
        lineStyle: { color: INK.primary, width: 2.5, type: 'dashed' as const },
        itemStyle: { color: INK.primary },
      },
    ],
  }
}

function annualIndexOption(annual: AnnualAuditPoint[], pollutant: string) {
  const years = annual.map((a) => String(a.year))
  return {
    tooltip: {
      trigger: 'axis' as const,
      formatter: (params: { dataIndex: number }[]) => {
        const a = annual[params[0]?.dataIndex ?? 0]
        if (!a) return ''
        return [
          `<b>Năm ${a.year} (2013 = 100)</b>`,
          `${pollutant} cố định thời tiết: <b>${fmtNum(a.norm_index_2013, 1)}</b> (${fmtSigned(a.norm_pct_vs_2013, 1)}%)`,
          `Đóng góp thời tiết (Δ): <b>${fmtSigned(a.met_anomaly, digitsOf(pollutant))} ${unitOf(pollutant)}</b>`,
          `EDGAR Năng lượng: <b>${fmtNum(a.edgar_energy_index, 1)}</b> · Công nghiệp: <b>${fmtNum(a.edgar_industry_index, 1)}</b>`,
          `EDGAR Giao thông: <b>${fmtNum(a.edgar_traffic_index, 1)}</b> · MEIC tổng: <b>${fmtNum(a.meic_emission_index, 1)}</b>`,
        ].join('<br/>')
      },
    },
    legend: { top: 0 },
    grid: { left: 10, right: 20, top: 48, bottom: 12, containLabel: true },
    xAxis: { type: 'category' as const, data: years, boundaryGap: false },
    yAxis: { type: 'value' as const, name: 'Chỉ số (2013 = 100)', min: 20 },
    series: [
      {
        name: `${POLLUTANT_META[pollutant]?.label ?? pollutant} (Cố định thời tiết)`,
        type: 'line',
        data: annual.map((a) => Number(a.norm_index_2013.toFixed(1))),
        symbolSize: 8,
        lineStyle: { color: SERIES.blue, width: 3 },
        itemStyle: { color: SERIES.blue },
      },
      {
        name: 'EDGAR Năng lượng',
        type: 'line',
        data: annual.map((a) => (a.edgar_energy_index == null ? null : Number(a.edgar_energy_index.toFixed(1)))),
        lineStyle: { color: SERIES.orange, width: 2, type: 'dashed' as const },
        itemStyle: { color: SERIES.orange },
      },
      {
        name: 'EDGAR Công nghiệp',
        type: 'line',
        data: annual.map((a) => (a.edgar_industry_index == null ? null : Number(a.edgar_industry_index.toFixed(1)))),
        lineStyle: { color: SERIES.violet, width: 2, type: 'dashed' as const },
        itemStyle: { color: SERIES.violet },
      },
      {
        name: 'EDGAR Giao thông',
        type: 'line',
        data: annual.map((a) => (a.edgar_traffic_index == null ? null : Number(a.edgar_traffic_index.toFixed(1)))),
        lineStyle: { color: SERIES.yellow, width: 2, type: 'dotted' as const },
        itemStyle: { color: SERIES.yellow },
      },
      {
        name: 'MEIC tổng phát thải',
        type: 'line',
        data: annual.map((a) => (a.meic_emission_index == null ? null : Number(a.meic_emission_index.toFixed(1)))),
        lineStyle: { color: SERIES.aqua, width: 2 },
        itemStyle: { color: SERIES.aqua },
      },
    ],
  }
}

function whatifHeatmapOption(data: PolicyWhatIfResponse) {
  const years = ['2013', '2014', '2015', '2016', '2017']
  const vals = data.matrix.map((c) => c.counterfactual_mean)
  const minVal = Math.min(...vals)
  const maxVal = Math.max(...vals)
  const d = digitsOf(data.pollutant)
  return {
    tooltip: {
      position: 'top' as const,
      formatter: (p: { value: [number, number, number] }) => {
        const [xIdx, yIdx] = p.value
        const wYr = 2013 + xIdx
        const eYr = 2013 + yIdx
        const cell = data.matrix.find((c) => c.emission_year === eYr && c.weather_year === wYr)
        if (!cell) return ''
        return [
          `<b>Phát thải năm ${eYr} × Thời tiết năm ${wYr}</b>`,
          `Nồng độ giả định: <b>${fmtNum(cell.counterfactual_mean, d)} ${unitOf(data.pollutant)}</b>`,
          `Thực đo năm ${wYr}: ${fmtNum(cell.observed_mean, d)} (Δ = <b>${fmtSigned(cell.delta_vs_actual, d)}</b>)`,
          data.pollutant === 'PM2.5'
            ? `Giờ ≥ 115: ${cell.observed_hours_ge_115.toLocaleString('vi-VN')} → <b>${cell.counterfactual_hours_ge_115.toLocaleString('vi-VN')}</b> (${cell.delta_hours_ge_115 >= 0 ? '+' : ''}${cell.delta_hours_ge_115.toLocaleString('vi-VN')})`
            : '',
        ]
          .filter(Boolean)
          .join('<br/>')
      },
    },
    grid: { left: 68, right: 20, top: 18, bottom: 48 },
    xAxis: { type: 'category' as const, data: years, name: 'Thời tiết năm', nameLocation: 'middle', nameGap: 30 },
    yAxis: { type: 'category' as const, data: years, name: 'Phát thải năm', nameLocation: 'middle', nameGap: 48 },
    visualMap: {
      min: minVal,
      max: maxVal,
      show: false,
      inRange: { color: ['#eef5fd', '#fed7aa', '#fb923c', '#dc2626'] },
    },
    series: [
      {
        type: 'heatmap',
        data: data.matrix.map((c) => [c.weather_year - 2013, c.emission_year - 2013, Number(c.counterfactual_mean.toFixed(1))]),
        label: {
          show: true,
          formatter: (p: { value: [number, number, number] }) => fmtNum(p.value[2], d),
          color: INK.primary,
          fontWeight: 600,
        },
        itemStyle: { borderColor: '#fff', borderWidth: 2 },
      },
    ],
  }
}

function stationAuditOption(rows: StationAuditRow[], pollutant: string) {
  return {
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'shadow' as const },
      formatter: (params: { dataIndex: number }[]) => {
        const r = rows[params[0]?.dataIndex ?? 0]
        if (!r) return ''
        return [
          `<b>${r.station_name}</b> (${r.district})`,
          `Thực đo (2013 → 2017): <b>${fmtSigned(r.obs_pct_change_2013_2017, 1)}%</b> (${fmtNum(r.observed_2013, 1)} → ${fmtNum(r.observed_2017, 1)})`,
          `Cố định thời tiết: <b>${fmtSigned(r.norm_pct_change_2013_2017, 1)}%</b> (${fmtNum(r.norm_seasonal_2013, 1)} → ${fmtNum(r.norm_seasonal_2017, 1)})`,
          `Kiểm kê EDGAR ô lưới: <b>${r.edgar_pct_change_2013_2017 == null ? '—' : `${fmtSigned(r.edgar_pct_change_2013_2017, 1)}%`}</b>`,
        ].join('<br/>')
      },
    },
    legend: { top: 0 },
    grid: { left: 10, right: 24, top: 40, bottom: 8, containLabel: true },
    xAxis: {
      type: 'value' as const,
      name: `% thay đổi ${pollutant} (2013 → 2017)`,
      axisLabel: { formatter: (v: number) => `${v}%` },
    },
    yAxis: { type: 'category' as const, inverse: true, data: rows.map((r) => r.station_name) },
    series: [
      {
        name: 'Thực đo (%)',
        type: 'bar',
        data: rows.map((r) => Number(r.obs_pct_change_2013_2017.toFixed(1))),
        itemStyle: { color: NEUTRAL_SERIES.soft, borderRadius: [0, 3, 3, 0] },
      },
      {
        name: 'Đã cố định thời tiết (%)',
        type: 'bar',
        data: rows.map((r) => Number(r.norm_pct_change_2013_2017.toFixed(1))),
        itemStyle: { color: SERIES.blue, borderRadius: [0, 3, 3, 0] },
      },
      {
        name: 'Kiểm kê EDGAR (%)',
        type: 'bar',
        data: rows.map((r) => (r.edgar_pct_change_2013_2017 == null ? null : Number(r.edgar_pct_change_2013_2017.toFixed(1)))),
        itemStyle: { color: SERIES.orange, borderRadius: [0, 3, 3, 0] },
      },
    ],
  }
}

export function PolicyAuditPage() {
  const [overview, setOverview] = useState<PolicyOverviewResponse | null>(null)
  const [stations, setStations] = useState<Station[]>([])
  const [trends, setTrends] = useState<PolicyTrendsResponse | null>(null)
  const [stationAudit, setStationAudit] = useState<PolicyStationsResponse | null>(null)
  const [whatif, setWhatif] = useState<PolicyWhatIfResponse | null>(null)

  const [pollutant, setPollutant] = useState('PM2.5')
  const [stationKey, setStationKey] = useState('0')
  const [whatifPollutant, setWhatifPollutant] = useState('PM2.5')
  const [emissionYear, setEmissionYear] = useState('2013')
  const [weatherYear, setWeatherYear] = useState('2017')

  const [loading, setLoading] = useState(true)
  const [busyTrends, setBusyTrends] = useState(false)
  const [busyWhatIf, setBusyWhatIf] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    Promise.all([fetchPolicyOverview(), fetchStations()])
      .then(([ov, st]) => {
        if (!alive) return
        setOverview(ov)
        setStations(st)
      })
      .catch((e) => alive && setError(String(e.message ?? e)))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
  }, [])

  useEffect(() => {
    let alive = true
    setBusyTrends(true)
    Promise.all([fetchPolicyTrends(pollutant, Number(stationKey)), fetchPolicyStations(pollutant)])
      .then(([tr, sa]) => {
        if (!alive) return
        setTrends(tr)
        setStationAudit(sa)
      })
      .catch((e) => alive && setError(String(e.message ?? e)))
      .finally(() => alive && setBusyTrends(false))
    return () => {
      alive = false
    }
  }, [pollutant, stationKey])

  useEffect(() => {
    let alive = true
    setBusyWhatIf(true)
    fetchPolicyWhatIf(whatifPollutant, Number(emissionYear), Number(weatherYear))
      .then((res) => alive && setWhatif(res))
      .catch((e) => alive && setError(String(e.message ?? e)))
      .finally(() => alive && setBusyWhatIf(false))
    return () => {
      alive = false
    }
  }, [whatifPollutant, emissionYear, weatherYear])

  const stationOptions = useMemo(
    () => [
      { value: '0', label: 'Toàn Bắc Kinh (12 trạm)' },
      ...stations.map((s) => ({ value: String(s.station_key), label: `${s.station_name} (${s.district})` })),
    ],
    [stations],
  )

  if (loading) return <LoadingBlock height={360} />
  if (error && !overview) return <ErrorAlert title="Không tải được dữ liệu đánh giá chính sách" message={error} />
  if (!overview) return null

  const yearOptions = overview.years.map((y) => ({ value: String(y), label: `Năm ${y}` }))

  return (
    <Stack gap="lg">
      <PageHeader
        title="Đánh giá Chính sách & Khử nhiễu Thời tiết (2013–2017)"
        description="Cố định mặt bằng thời tiết bằng Học máy (0% biến PM2.5 quá khứ, 0% EDGAR trong đầu vào) trên 5 nguồn dữ liệu để đánh giá hiệu quả Kế hoạch Khí sạch Bắc Kinh 2013–2017 và mô phỏng kịch bản What-If."
        actions={
          <Group gap="xs">
            <Badge color="brand" variant="light">
              {overview.cv_protocol}
            </Badge>
            <Badge color="teal" variant="light">
              {overview.feature_count} biến thời tiết & thời gian
            </Badge>
          </Group>
        }
      />

      {error && <ErrorAlert title="Lỗi tải bộ lọc đánh giá chính sách" message={error} />}

      <Alert icon={<IconInfoCircle size={18} />} color="blue" variant="light">
        <Text size="sm">
          <b>Nguyên tắc khoa học (Grange 2018; Vu et al., ACP 2019):</b> Mô hình chỉ dùng điều kiện thời tiết (UCI + Open-Meteo ERA5 <b>PBL</b> + quỹ đạo gió ngược <b>HYSPLIT</b>) và mốc thời gian để cố định thời tiết qua các năm. Kiểm kê phát thải <b>EDGAR HTAP v3</b> và <b>MEIC</b> bị loại hoàn toàn khỏi đầu vào để dùng làm chuẩn đối chiếu độc lập.
        </Text>
      </Alert>

      {/* Block 1: 6-Pollutant Policy Scorecard */}
      <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="md">
        {overview.scorecard.map((item) => {
          const isRise = item.norm_pct_change_2013_2017 > 0
          return (
            <Paper key={item.pollutant} withBorder p="md">
              <Metric
                label={`${POLLUTANT_META[item.pollutant]?.label ?? item.pollutant} (2013 → 2017)`}
                value={`${fmtSigned(item.norm_pct_change_2013_2017, 1)}%`}
                size="sm"
                hint={`Thực đo: ${fmtSigned(item.obs_pct_change_2013_2017, 1)}% · Vu 2019: ${fmtSigned(item.vu_2019_pct_change, 0)}%`}
              >
                <Badge color={isRise ? 'red' : 'teal'} size="sm" mt={2}>
                  {fmtNum(item.norm_2013, digitsOf(item.pollutant))} → {fmtNum(item.norm_2017, digitsOf(item.pollutant))} {unitOf(item.pollutant)}
                </Badge>
              </Metric>
            </Paper>
          )
        })}
      </SimpleGrid>

      <Panel
        title="Bảng điểm Chính sách 5 năm trên 6 chất ô nhiễm & Đối chiếu bài báo Vu et al. (2019)"
        description="So sánh % thay đổi 2013 → 2017 giữa số đo thô, mô hình cố định thời tiết của nhóm (có bổ sung Open-Meteo PBL & 14-day block CV) và mốc công bố trong Vu et al. (2019, ACP)."
      >
        <Chart
          option={scorecardOption(overview.scorecard)}
          height={310}
          label="So sánh % thay đổi 2013 đến 2017 trên 6 chất ô nhiễm giữa thực đo, cố định thời tiết và Vu et al. 2019"
        />
      </Panel>

      {/* Block 2: 60-Month Trends & External EDGAR / MEIC Alignment */}
      <FilterBar busy={busyTrends}>
        <Box>
          <Text size="xs" fw={500} c="dimmed" mb={6}>
            Chất ô nhiễm
          </Text>
          <SegmentedControl
            value={pollutant}
            onChange={setPollutant}
            data={overview.pollutants.map((p) => ({ value: p, label: POLLUTANT_META[p]?.label ?? p }))}
          />
        </Box>
        <Select
          label="Phạm vi quan trắc"
          value={stationKey}
          onChange={(v) => v && setStationKey(v)}
          data={stationOptions}
          w={260}
        />
      </FilterBar>

      {trends && (
        <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="lg">
          <Panel
            title={`Chuỗi 60 tháng ${POLLUTANT_META[pollutant]?.label ?? pollutant} — ${trends.station_name}`}
            description="Đường nét đứt là xu hướng đã khử cả biến động thời tiết lẫn chu kỳ mùa vụ (2013–2017)."
            busy={busyTrends}
          >
            <Chart
              option={monthlyTrendOption(trends.monthly, pollutant)}
              height={320}
              label={`Chuỗi 60 tháng ${POLLUTANT_META[pollutant]?.label ?? pollutant} thực đo và cố định thời tiết`}
            />
          </Panel>

          <Panel
            title={`Đối chiếu độc lập với Kiểm kê Phát thải EDGAR & MEIC (2013 = 100)`}
            description="So sánh chỉ số cố định thời tiết (cấp thành phố) với các ngành phát thải trong EDGAR HTAP v3 và MEIC (không đưa vào input ML)."
            busy={busyTrends}
          >
            <Chart
              option={annualIndexOption(trends.annual, pollutant)}
              height={320}
              label={`Đối chiếu chỉ số cố định thời tiết ${POLLUTANT_META[pollutant]?.label ?? pollutant} với EDGAR và MEIC`}
            />
          </Panel>
        </SimpleGrid>
      )}

      {/* Block 3: Interactive 5x5 Counterfactual What-If Simulator */}
      <Panel
        title="Mô phỏng Kịch bản Phản thực tế What-If (Mức phát thải năm A × Thời tiết năm B)"
        description="Giữ nguyên điều kiện khí tượng thực tế của Năm Thời tiết, thay đổi mốc chính sách phát thải sang Năm Phát thải để lượng hóa tác động của chính sách 5 năm."
        busy={busyWhatIf}
        actions={
          <Group gap="sm" wrap="wrap">
            <Select
              size="xs"
              label="Chất"
              value={whatifPollutant}
              onChange={(v) => v && setWhatifPollutant(v)}
              data={overview.whatif_pollutants.map((p) => ({ value: p, label: POLLUTANT_META[p]?.label ?? p }))}
              w={110}
            />
            <Select
              size="xs"
              label="Mức phát thải năm"
              value={emissionYear}
              onChange={(v) => v && setEmissionYear(v)}
              data={yearOptions}
              w={130}
            />
            <Select
              size="xs"
              label="Gặp thời tiết năm"
              value={weatherYear}
              onChange={(v) => v && setWeatherYear(v)}
              data={yearOptions}
              w={130}
            />
          </Group>
        }
      >
        {whatif && (
          <Stack gap="md">
            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
              <Paper withBorder p="md" bg="gray.0">
                <Metric
                  label={`Thực đo năm ${whatif.weather_year} (${POLLUTANT_META[whatif.pollutant]?.label ?? whatif.pollutant})`}
                  value={fmtNum(whatif.selected_city.observed_mean, digitsOf(whatif.pollutant))}
                  unit={unitOf(whatif.pollutant)}
                  size="sm"
                />
              </Paper>
              <Paper withBorder p="md" bg="gray.0">
                <Metric
                  label={`Giả định: Phát thải ${whatif.emission_year} × Thời tiết ${whatif.weather_year}`}
                  value={fmtNum(whatif.selected_city.counterfactual_mean, digitsOf(whatif.pollutant))}
                  unit={unitOf(whatif.pollutant)}
                  size="sm"
                  hint={`Chênh lệch: ${fmtSigned(whatif.selected_city.delta_vs_actual, digitsOf(whatif.pollutant))} ${unitOf(whatif.pollutant)} (${fmtSigned(whatif.selected_city.delta_pct_vs_actual, 1)}%)`}
                />
              </Paper>
              <Paper withBorder p="md" bg="gray.0">
                <Metric
                  label={whatif.pollutant === 'PM2.5' ? 'Giờ-trạm vượt ngưỡng ≥ 115 µg/m³' : 'Tổng số giờ-trạm đánh giá'}
                  value={
                    whatif.pollutant === 'PM2.5'
                      ? `${whatif.selected_city.delta_hours_ge_115 >= 0 ? '+' : ''}${whatif.selected_city.delta_hours_ge_115.toLocaleString('vi-VN')}`
                      : whatif.selected_city.n_hours.toLocaleString('vi-VN')
                  }
                  size="sm"
                  hint={
                    whatif.pollutant === 'PM2.5'
                      ? `Thực tế: ${whatif.selected_city.observed_hours_ge_115.toLocaleString('vi-VN')} → Giả định: ${whatif.selected_city.counterfactual_hours_ge_115.toLocaleString('vi-VN')} giờ`
                      : `Trọn năm ${whatif.weather_year} trên 12 trạm`
                  }
                />
              </Paper>
            </SimpleGrid>

            <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="lg">
              <Box>
                <Text size="sm" fw={600} mb="xs">
                  Ma trận What-If 5×5 (Toàn Bắc Kinh, {unitOf(whatif.pollutant)})
                </Text>
                <Chart
                  option={whatifHeatmapOption(whatif)}
                  height={310}
                  label={`Ma trận phản thực tế What-If 5x5 cho ${POLLUTANT_META[whatif.pollutant]?.label ?? whatif.pollutant}`}
                />
              </Box>
              <Box>
                <Text size="sm" fw={600} mb="xs">
                  Tác động kịch bản theo 12 trạm (Phát thải {whatif.emission_year} × Thời tiết {whatif.weather_year})
                </Text>
                <Table.ScrollContainer minWidth={380}>
                  <Table striped highlightOnHover withTableBorder>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Trạm</Table.Th>
                        <Table.Th ta="right">Thực đo {whatif.weather_year}</Table.Th>
                        <Table.Th ta="right">Giả định</Table.Th>
                        <Table.Th ta="right">Chênh lệch</Table.Th>
                        {whatif.pollutant === 'PM2.5' && <Table.Th ta="right">Δ Giờ ≥115</Table.Th>}
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {whatif.stations.map((s) => (
                        <Table.Tr key={s.station_key}>
                          <Table.Td fw={500}>{s.station_name}</Table.Td>
                          <Table.Td ta="right" className="tabular">
                            {fmtNum(s.observed_mean, digitsOf(whatif.pollutant))}
                          </Table.Td>
                          <Table.Td ta="right" className="tabular">
                            {fmtNum(s.counterfactual_mean, digitsOf(whatif.pollutant))}
                          </Table.Td>
                          <Table.Td
                            ta="right"
                            className="tabular"
                            style={{ color: s.delta_vs_actual > 0 ? STATUS.critical : STATUS.good, fontWeight: 600 }}
                          >
                            {fmtSigned(s.delta_vs_actual, digitsOf(whatif.pollutant))}
                          </Table.Td>
                          {whatif.pollutant === 'PM2.5' && (
                            <Table.Td ta="right" className="tabular">
                              {s.delta_hours_ge_115 >= 0 ? `+${s.delta_hours_ge_115}` : s.delta_hours_ge_115}
                            </Table.Td>
                          )}
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              </Box>
            </SimpleGrid>
          </Stack>
        )}
      </Panel>

      {/* Block 4: 12-Station Audit & 3-Tier Ablation Validation */}
      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="lg">
        {stationAudit && (
          <Panel
            title={`Kiểm toán 12 trạm (${POLLUTANT_META[pollutant]?.label ?? pollutant}: 2013 → 2017)`}
            description="Đối chiếu mức thay đổi sau cố định thời tiết với biến động thực đo và kiểm kê EDGAR của từng ô lưới trạm."
            busy={busyTrends}
          >
            <Chart
              option={stationAuditOption(stationAudit.stations, pollutant)}
              height={360}
              label={`Kiểm toán 12 trạm cho ${POLLUTANT_META[pollutant]?.label ?? pollutant} giai đoạn 2013 đến 2017`}
            />
          </Panel>
        )}

        <Panel
          title="Kiểm chứng Mô hình Thời tiết — Ablation 3 tầng (14-Day Block CV)"
          description="Chứng minh đóng góp thật của Open-Meteo ERA5 (PBL + tích lũy 24h) và HYSPLIT Trajectory Cluster với 0% biến ô nhiễm quá khứ."
        >
          <Table.ScrollContainer minWidth={460}>
            <Table striped withTableBorder>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Chất</Table.Th>
                  <Table.Th ta="right">M0 (Bề mặt) R²</Table.Th>
                  <Table.Th ta="right">M1 (+PBL OM) R²</Table.Th>
                  <Table.Th ta="right">M2 (+HYSPLIT) R²</Table.Th>
                  <Table.Th ta="right">Tăng ΔR²</Table.Th>
                  <Table.Th ta="right">M2 MAE</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {overview.ablation.map((a) => (
                  <Table.Tr key={a.pollutant}>
                    <Table.Td fw={600}>{POLLUTANT_META[a.pollutant]?.label ?? a.pollutant}</Table.Td>
                    <Table.Td ta="right" className="tabular">
                      {fmtNum(a.m0_r2, 3)}
                    </Table.Td>
                    <Table.Td ta="right" className="tabular">
                      {fmtNum(a.m1_r2, 3)}
                    </Table.Td>
                    <Table.Td ta="right" fw={650} className="tabular" style={{ color: SERIES.blue }}>
                      {fmtNum(a.m2_r2, 3)}
                    </Table.Td>
                    <Table.Td ta="right" className="tabular" style={{ color: STATUS.good }}>
                      {fmtSigned(a.delta_r2_total, 3)}
                    </Table.Td>
                    <Table.Td ta="right" className="tabular">
                      {fmtNum(a.m2_mae, digitsOf(a.pollutant))}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          <Text size="xs" c="dimmed" mt="md">
            <b>Giới hạn khoa học:</b> Xu hướng cố định thời tiết phản ánh biến động phi khí tượng sau khi kiểm soát các yếu tố thời tiết đã quan sát, không trực tiếp gán tỷ lệ phần trăm cho từng loại phương tiện hay nhà máy riêng lẻ.
          </Text>
        </Panel>
      </SimpleGrid>
    </Stack>
  )
}
