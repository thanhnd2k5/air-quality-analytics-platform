import { Button, Group, SegmentedControl, Select, Text } from '@mantine/core'
import { DatePickerInput } from '@mantine/dates'
import { IconCalendar } from '@tabler/icons-react'
import dayjs from 'dayjs'
import { useEffect, useMemo, useState } from 'react'
import { fetchVirtual, type QualityMode, type VirtualPoint, type VirtualSeries } from '../api/quality'
import { fmtNum, fmtSigned } from '../format'
import { INK, NEUTRAL_SERIES, SERIES, STATUS } from '../theme'
import { Chart } from './Chart'
import { Panel } from './Panel'
import {
  DEFAULT_CASE_LABEL,
  DEFAULT_FOCUS,
  fmtHour,
  reasonText,
  WAREHOUSE_FLAG,
  type VirtualFocus,
} from './QualityShared'
import { EmptyState, ErrorAlert, LoadingBlock } from './States'

const SPANS = [
  { value: '72', label: '3 ngày' },
  { value: '168', label: '7 ngày' },
  { value: '744', label: '31 ngày' },
]

const OBS = 'Số đo của trạm'
const VIRTUAL = 'Trạm ảo'
const FLAGGED = 'Giờ nghi hỏng'

type Props = {
  focus: VirtualFocus
  onFocus: (focus: VirtualFocus) => void
  mode: QualityMode
  stations: { station_key: number; station_name: string }[]
  minDay?: string
  maxDay?: string
}

const isFlagged = (p: VirtualPoint, mode: QualityMode) => (mode === 'causal' ? p.causal_alarm : p.offline_alarm)
const reasonsOf = (p: VirtualPoint, mode: QualityMode) => (mode === 'causal' ? p.causal_reasons : p.offline_reasons)

function otherRange(data: VirtualSeries, i: number): [number, number] | null {
  const vals = data.others.map((o) => o.observed_pm25[i]).filter((v): v is number => v != null)
  return vals.length ? [Math.min(...vals), Math.max(...vals)] : null
}

/** The hour the caption describes: the picked hour, else the flagged hour furthest from the virtual station. */
function captionIndex(data: VirtualSeries, focus: VirtualFocus, mode: QualityMode) {
  const pts = data.points
  if (focus.hour) {
    const i = pts.findIndex((p) => p.event_time_local.slice(0, 16) === focus.hour!.slice(0, 16))
    if (i >= 0) return i
  }
  let best = -1
  pts.forEach((p, i) => {
    if (isFlagged(p, mode) && (best < 0 || Math.abs(p.z ?? 0) > Math.abs(pts[best].z ?? 0))) best = i
  })
  return best
}

/** Hour ticks on short windows, a date at each (or every third) midnight on long ones. */
function tickFilter(times: string[]) {
  const n = times.length
  const first = times[0] ? Date.parse(times[0].slice(0, 10)) : 0
  const stepH = n <= 72 ? 6 : 24
  const everyDays = n <= 168 ? 1 : 3
  return (_: number, t: string) => {
    const h = Number(t.slice(11, 13))
    if (stepH < 24) return h % stepH === 0
    return h === 0 && Math.round((Date.parse(t.slice(0, 10)) - first) / 86_400_000) % everyDays === 0
  }
}

const tick = (t: string) => (t.slice(11, 13) === '00' ? `${t.slice(8, 10)}/${t.slice(5, 7)}` : `${t.slice(11, 13)}h`)

const dot = (color: string) =>
  `<span style="display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:${color}"></span>`

/** Observed PM2.5 of one station against its virtual station, the other stations faint behind. */
export function QualityVirtualChart({ focus, onFocus, mode, stations, minDay, maxDay }: Props) {
  // The last answer and the focus it was for: the old chart stays (dimmed) while a new one loads.
  const [result, setResult] = useState<{ focus: VirtualFocus; data: VirtualSeries | null; error: string | null } | null>(
    null,
  )

  useEffect(() => {
    let cancelled = false
    const end = focus.start ? dayjs(focus.start).add(focus.hours - 1, 'hour').format('YYYY-MM-DDTHH:mm') : null
    fetchVirtual({ station: focus.station, start: focus.start, end })
      .then((d) => !cancelled && setResult({ focus, data: d, error: null }))
      .catch((e: Error) => !cancelled && setResult((r) => ({ focus, data: r?.data ?? null, error: e.message })))
    return () => {
      cancelled = true
    }
  }, [focus])

  const data = result?.data ?? null
  const error = result?.error ?? null
  const busy = result != null && result.focus !== focus
  const cap = data ? captionIndex(data, focus, mode) : -1
  const capTime = cap >= 0 && data ? data.points[cap].event_time_local : null
  const othersName = data ? `${data.others.length} trạm khác` : 'Trạm khác'

  const option = useMemo(() => {
    if (!data) return null
    const pts = data.points
    const times = pts.map((p) => p.event_time_local)
    return {
      tooltip: {
        trigger: 'axis',
        formatter: (params: { dataIndex: number }[]) => {
          const i = params[0]?.dataIndex ?? 0
          const p = pts[i]
          if (!p) return ''
          const range = otherRange(data, i)
          const ug = (v: number | null) => (v == null ? '—' : `${fmtNum(v)} µg/m³`)
          const lines = [
            `<b>${fmtHour(p.event_time_local)}</b>`,
            `${dot(SERIES.blue)}${OBS}: <b>${ug(p.observed_pm25)}</b>`,
            `${dot(SERIES.orange)}${VIRTUAL}: <b>${ug(p.virtual_pm25)}</b>` +
              (p.z != null ? ` <span style="color:${INK.muted}">z ${fmtSigned(p.z)}</span>` : ''),
            `${dot(NEUTRAL_SERIES.soft)}${othersName}: ${range ? `${fmtNum(range[0], 0)}–${fmtNum(range[1], 0)} µg/m³` : '—'}`,
          ]
          if (isFlagged(p, mode)) lines.push(`${dot(STATUS.critical)}Nghi hỏng: ${reasonText(reasonsOf(p, mode))}`)
          if (p.data_quality_status) {
            lines.push(
              `<span style="color:${INK.muted}">Cờ trong kho: ${WAREHOUSE_FLAG[p.data_quality_status] ?? p.data_quality_status}</span>`,
            )
          }
          return lines.join('<br/>')
        },
      },
      legend: { data: [OBS, VIRTUAL, othersName, { name: FLAGGED, icon: 'circle' }] },
      grid: { left: 8, right: 16, top: 36, bottom: 4, containLabel: true },
      xAxis: {
        type: 'category',
        data: times,
        boundaryGap: false,
        axisLabel: { formatter: tick, interval: tickFilter(times), hideOverlap: false },
      },
      yAxis: { type: 'value', name: 'µg/m³' },
      series: [
        ...data.others.map((o) => ({
          name: othersName,
          type: 'line',
          data: o.observed_pm25,
          showSymbol: false,
          silent: true,
          color: NEUTRAL_SERIES.soft,
          lineStyle: { width: 1, opacity: 0.4 },
          emphasis: { disabled: true },
          z: 1,
        })),
        {
          name: VIRTUAL,
          type: 'line',
          data: pts.map((p) => p.virtual_pm25),
          showSymbol: false,
          color: SERIES.orange,
          lineStyle: { width: 2, type: 'dashed' },
          z: 2,
        },
        {
          name: OBS,
          type: 'line',
          data: pts.map((p) => p.observed_pm25),
          showSymbol: false,
          color: SERIES.blue,
          lineStyle: { width: 2 },
          z: 3,
          ...(capTime
            ? {
                markLine: {
                  symbol: 'none',
                  silent: true,
                  label: { show: false },
                  lineStyle: { color: INK.muted, type: 'solid', width: 1, opacity: 0.6 },
                  data: [{ xAxis: capTime }],
                },
              }
            : {}),
        },
        {
          name: FLAGGED,
          type: 'scatter',
          data: pts.map((p) => (isFlagged(p, mode) && p.observed_pm25 != null ? p.observed_pm25 : '-')),
          symbolSize: 10,
          color: STATUS.critical,
          itemStyle: { borderColor: INK.surface, borderWidth: 2 },
          z: 4,
        },
      ],
    }
  }, [data, mode, capTime, othersName])

  const currentStation = data?.station_key ?? focus.station
  const currentStart = data?.start.slice(0, 16) ?? focus.start
  const isDefault = focus === DEFAULT_FOCUS

  const range = data && cap >= 0 ? otherRange(data, cap) : null
  const capPoint = data && cap >= 0 ? data.points[cap] : null
  const capReasons = capPoint ? reasonsOf(capPoint, mode) : []
  const flaggedCount = data ? data.points.filter((p) => isFlagged(p, mode)).length : 0
  // The hours actually returned (a window past the end of the data stops early).
  const first = data?.points[0]?.event_time_local ?? data?.start
  const last = data?.points[data.points.length - 1]?.event_time_local ?? data?.end

  return (
    <Panel
      title={data ? data.station_name : 'Số đo và trạm ảo'}
      description={data ? `${fmtHour(first)} – ${fmtHour(last)}` : undefined}
      busy={busy}
      actions={
        <Group gap="sm" wrap="wrap">
          <Select
            aria-label="Trạm"
            data={stations.map((s) => ({ value: String(s.station_key), label: s.station_name }))}
            value={currentStation != null ? String(currentStation) : null}
            onChange={(v) =>
              v && onFocus({ station: Number(v), start: currentStart, hours: focus.hours, hour: focus.hour ?? capTime })
            }
            allowDeselect={false}
            w={170}
            disabled={!stations.length}
          />
          <DatePickerInput
            aria-label="Từ ngày"
            value={currentStart?.slice(0, 10) ?? null}
            onChange={(d) => d && onFocus({ station: currentStation, start: `${d}T00:00`, hours: focus.hours, hour: null })}
            minDate={minDay}
            maxDate={maxDay}
            valueFormat="DD/MM/YYYY"
            leftSection={<IconCalendar size={16} stroke={1.5} />}
            leftSectionPointerEvents="none"
            popoverProps={{ shadow: 'md' }}
            w={150}
          />
          <SegmentedControl
            aria-label="Độ dài"
            data={SPANS}
            value={String(focus.hours)}
            onChange={(v) => onFocus({ station: currentStation, start: currentStart, hours: Number(v), hour: focus.hour })}
          />
          {!isDefault && (
            <Button variant="subtle" onClick={() => onFocus(DEFAULT_FOCUS)}>
              Về {DEFAULT_CASE_LABEL.toLowerCase()}
            </Button>
          )}
        </Group>
      }
    >
      {error && <ErrorAlert title="Không tải được chuỗi trạm ảo" message={error} />}
      {!data || !option ? (
        error ? null : <LoadingBlock height={320} />
      ) : !data.points.length ? (
        <EmptyState title="Không có số đo trong khoảng này" />
      ) : (
        <>
          <Chart
            option={option}
            height={330}
            label={`Biểu đồ đường PM2.5 theo giờ của trạm ${data.station_name} và trạm ảo, từ ${fmtHour(first)} đến ${fmtHour(last)}; ${flaggedCount} giờ nghi hỏng được đánh dấu.`}
          />
          <Text size="sm" mt="sm">
            {capPoint ? (
              <>
                <Text span fw={600}>
                  {fmtHour(capPoint.event_time_local)}
                </Text>
                {capReasons.length ? ` · ${reasonText(capReasons)}` : ''}: số đo{' '}
                <Text span fw={600}>
                  {fmtNum(capPoint.observed_pm25)} µg/m³
                </Text>
                , trạm ảo {fmtNum(capPoint.virtual_pm25)}
                {range ? `, ${othersName} ${fmtNum(range[0], 0)}–${fmtNum(range[1], 0)}` : ''} µg/m³
                {capPoint.data_quality_status
                  ? `; kho ghi “${WAREHOUSE_FLAG[capPoint.data_quality_status] ?? capPoint.data_quality_status}”`
                  : ''}
                .
              </>
            ) : (
              <Text span c="dimmed">
                Không có giờ nghi hỏng ở {data.station_name} trong khoảng này.
              </Text>
            )}
            {data.truncated && (
              <Text span c="dimmed">
                {' '}
                Tối đa {fmtNum(data.max_hours / 24, 0)} ngày một lần xem.
              </Text>
            )}
          </Text>
        </>
      )}
    </Panel>
  )
}
