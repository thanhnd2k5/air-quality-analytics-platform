import { Anchor, Group, SegmentedControl, Select, SimpleGrid, Stack, Tabs, Text } from '@mantine/core'
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  fetchAlertV3Summary,
  fetchAlertV3Timeline,
  type AlertPoint,
  type AlertV3Point,
  type AlertV3Summary,
  type AlertV3Timeline,
} from '../api/alerts'
import { fetchEpisodeEndSummary, type EpisodeEndSummary } from '../api/episodeEnd'
import { fetchStations, type Station } from '../api/stations'
import { CompareStat, HowToRead } from '../components/AlertV3Common'
import { AlertV3SwitchTable } from '../components/AlertV3SwitchTable'
import { AlertV3SwitchTimeline } from '../components/AlertV3SwitchTimeline'
import { ciText, count, pct, toneOf, toneOfCI } from '../components/AlertV3Utils'
import { DateField } from '../components/DateField'
import { EpisodeEndNote } from '../components/EpisodeEndNote'
import { ModelExplainer } from '../components/ModelExplainer'
import { PageHeader } from '../components/PageHeader'
import { Panel } from '../components/Panel'
import { EmptyState, ErrorAlert, LoadingBlock } from '../components/States'
import { fmtNum, fmtSigned } from '../format'

type Model = 'v1_locked' | 'v3_flip'

const MODELS: { value: Model; label: string }[] = [
  { value: 'v1_locked', label: 'Mô hình cũ' },
  { value: 'v3_flip', label: 'Đổi trạng thái' },
]

// Opening view of the timeline: the 3-day station window of the test split with the most switch hours
// (17), picked by that count alone, not by which model does better there (old 3/17, new 5/17 correct).
const DEFAULT_VIEW = { station: '12', from: '2016-07-17', to: '2016-07-19' }

function errorText(err: unknown) {
  return err instanceof Error ? err.message : String(err)
}

function toAlertPoints(t: AlertV3Timeline): AlertPoint[] {
  return t.series.map((p) => ({
    target_time: p.target_time,
    actual_pm25: p.pm25_target,
    predicted_proba: p.p_alert,
    actual_alert: p.y_alert,
    predicted_alert: p.pred_alert,
    persistence_alert: p.persistence_alert,
    outcome: p.outcome,
  }))
}

function Kpis({ old, flip }: { old: AlertV3Summary; flip: AlertV3Summary }) {
  const o = old.model
  const f = flip.model
  const f1 = ((f.binary.f1 ?? 0) - (o.binary.f1 ?? 0)) * 100
  const onsets = f.binary.onsets_detected - o.binary.onsets_detected
  const fp = f.binary.fp - o.binary.fp
  const sw = ((f.switch.all.accuracy ?? 0) - (o.switch.all.accuracy ?? 0)) * 100
  const ci = flip.delta_ci ?? {}
  return (
    <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing="md">
      <CompareStat
        label="F1 (thước đo chính)"
        value={pct(f.binary.f1)}
        baseName="cũ"
        baseValue={pct(o.binary.f1)}
        delta={`${fmtSigned(f1)} điểm`}
        tone={toneOfCI(ci.f1, true, toneOf(f1, true, 0.5))}
        ci={ciText(ci.f1, 100, 1, 'điểm')}
      />
      <CompareStat
        label="Báo trước lúc ô nhiễm bắt đầu"
        value={count(f.binary.onsets_detected)}
        unit={`/ ${count(f.binary.onsets)} lần`}
        baseName="cũ"
        baseValue={count(o.binary.onsets_detected)}
        delta={fmtSigned(onsets, 0)}
        tone={toneOfCI(ci.onsets_detected, true, toneOf(onsets, true))}
        ci={ciText(ci.onsets_detected, 1, 0)}
      />
      <CompareStat
        label="Báo nhầm"
        value={count(f.binary.fp)}
        unit="giờ"
        baseName="cũ"
        baseValue={count(o.binary.fp)}
        delta={fmtSigned(fp, 0)}
        tone={toneOfCI(ci.false_alarms, false, toneOf(fp, false))}
        ci={ciText(ci.false_alarms, 1, 0)}
      />
      <CompareStat
        label="Đúng ở giờ đổi trạng thái"
        value={pct(f.switch.all.accuracy)}
        unit={`của ${count(f.switch.all.n)} giờ`}
        baseName="cũ"
        baseValue={pct(o.switch.all.accuracy)}
        delta={`${fmtSigned(sw)} điểm`}
        tone={toneOfCI(ci.switch_accuracy, true, toneOf(sw, true, 0.5))}
        ci={ciText(ci.switch_accuracy, 100, 1, 'điểm')}
      />
    </SimpleGrid>
  )
}

function readingNotes(old: AlertV3Summary, flip: AlertV3Summary) {
  const thr = count(flip.alert_threshold)
  const o = old.model
  const f = flip.model
  const p = flip.persistence
  const change = (a: number, b: number) => (b > a ? 'tăng' : b < a ? 'giảm' : 'giữ nguyên')
  const f1Tone = toneOfCI(flip.delta_ci?.f1, true, toneOf(((f.binary.f1 ?? 0) - (o.binary.f1 ?? 0)) * 100, true, 0.5))
  const f1Word =
    f1Tone === 'unsure'
      ? 'chưa chắc khác (khoảng tin cậy 95% của chênh lệch chứa 0)'
      : f1Tone === 'same'
        ? 'gần như không đổi'
        : f1Tone === 'better'
          ? 'tăng'
          : 'giảm'
  return [
    <>
      <b>Giờ đổi trạng thái</b>: giờ tới nằm khác phía ngưỡng {thr} µg/m³ so với giờ này, lên (sạch → vượt) hoặc xuống
      (vượt → sạch). Chỉ chiếm {pct(f.switch.all.n / flip.n)} số giờ của tập kiểm tra.
    </>,
    <>
      <b>Cách học mới</b>: không có dấu hiệu gì thì giữ nguyên trạng thái. Hai mô hình nhỏ, mô hình “lên” chỉ học trên
      các giờ đang dưới {thr}, mô hình “xuống” chỉ học trên các giờ đang từ {thr} trở lên. Cùng một mức bụi hiện tại,
      mô hình phải dựa vào thứ khác (trạm xung quanh, trạm đầu gió, thời tiết) để biết giờ tới có đổi không.
    </>,
    <>
      <b>Nói cho đúng</b>: PM2.5 hiện tại vẫn là yếu tố quan trọng nhất (bụi thay đổi chậm). Cái khác là ở giờ khó: mô
      hình mới dùng thêm trạm lân cận và trạm đầu gió, nhóm mà mô hình cũ không có.
    </>,
    <>
      <b>Persistence</b> báo giờ tới y như giờ này, nên luôn sai ở giờ đổi trạng thái ({pct(p.switch.all.accuracy, 0)}) và
      luôn đúng ở các giờ còn lại; vì vậy F1 của nó đã cao ({pct(p.binary.f1)}).
    </>,
    <>
      <b>F1</b> {f1Word} ({pct(o.binary.f1)} → {pct(f.binary.f1)}), nhưng cách sai thì khác: số lần ô nhiễm bắt đầu
      được báo trước {change(o.binary.onsets_detected, f.binary.onsets_detected)} ({count(o.binary.onsets_detected)} →{' '}
      {count(f.binary.onsets_detected)} / {count(f.binary.onsets)}), báo nhầm {change(o.binary.fp, f.binary.fp)} (
      {count(o.binary.fp)} → {count(f.binary.fp)} giờ), đúng ở giờ xuống{' '}
      {change(o.switch.down.correct, f.switch.down.correct)} ({pct(o.switch.down.accuracy)} → {pct(f.switch.down.accuracy)}).
    </>,
    <>
      <b>τ (ngưỡng đổi)</b>: đang dưới {thr} chỉ báo khi khả năng lên ≥ {pct(flip.tau_up, 0)}; đang từ {thr} trở lên chỉ
      thôi báo khi khả năng xuống ≥ {pct(flip.tau_down, 0)}. Hai ngưỡng chọn trên tập validation.
    </>,
  ]
}

function episodeEndNote(s: EpisodeEndSummary) {
  const hours = (v: number | null) => (v == null ? '—' : `${fmtNum(v, 1)} giờ`)
  const st = s.station
  const city = s.city
  return (
    <>
      <b>Bao giờ đợt ô nhiễm hết</b> (tab Theo giờ, bấm vào một giờ ≥ {count(s.threshold)}): {s.model_label} đoán số giờ
      còn lại tới giờ đầu tiên dưới {count(s.threshold)}, chỉ dùng dữ liệu đến giờ đó. Trên tập kiểm tra ({count(st.n_episodes)}{' '}
      đợt theo trạm), sai số trung vị {hours(st.model.median_abs_error_h.point)}, đúng trong ±{s.within_hours} giờ{' '}
      {pct(st.model.within_3h.point, 0)}; mốc Kaplan–Meier (chỉ dựa vào số giờ đợt đã kéo dài và mùa){' '}
      {hours(st.km.median_abs_error_h.point)}, {pct(st.km.within_3h.point, 0)}. Tính mỗi đợt cả thành phố một phiếu (
      {count(city.n_episodes)} đợt): {hours(city.model.median_abs_error_h.point)} so với{' '}
      {hours(city.km.median_abs_error_h.point)}. Lý do chính là nhóm dữ liệu làm số giờ dự kiến lệch nhiều nhất so với
      một giờ bình thường trong đợt, cùng trạm và cùng mùa.
    </>
  )
}

export function FlipAlertPage() {
  const [old, setOld] = useState<AlertV3Summary | null>(null)
  const [flip, setFlip] = useState<AlertV3Summary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [stations, setStations] = useState<Station[]>([])
  const [tab, setTab] = useState<string | null>('compare')

  const [stationKey, setStationKey] = useState(DEFAULT_VIEW.station)
  const [dateFrom, setDateFrom] = useState(DEFAULT_VIEW.from)
  const [dateTo, setDateTo] = useState(DEFAULT_VIEW.to)
  const [model, setModel] = useState<Model>('v3_flip')
  // The last answer, tagged with the query it belongs to: loading = the tag differs from the query.
  const [loaded, setLoaded] = useState<{ key: string; timeline: AlertV3Timeline | null; error: string | null } | null>(
    null,
  )
  const [explain, setExplain] = useState(false)
  const [episodeEnd, setEpisodeEnd] = useState<EpisodeEndSummary | null>(null)
  // Clicked hour, tagged with the view it belongs to: another station or date range clears it.
  const [picked, setPicked] = useState<{ view: string; time: string } | null>(null)

  useEffect(() => {
    Promise.all([fetchAlertV3Summary(1, 'v1_locked'), fetchAlertV3Summary(1, 'v3_flip')])
      .then(([o, f]) => {
        setOld(o)
        setFlip(f)
      })
      .catch((err: unknown) => setError(errorText(err)))
    fetchStations()
      .then(setStations)
      .catch(() => setStations([]))
    fetchEpisodeEndSummary()
      .then(setEpisodeEnd)
      .catch(() => setEpisodeEnd(null))
  }, [])

  const queryKey = `${stationKey}|${model}|${dateFrom}|${dateTo}`
  useEffect(() => {
    let cancelled = false
    const key = `${stationKey}|${model}|${dateFrom}|${dateTo}`
    fetchAlertV3Timeline({ station: Number(stationKey), horizon: 1, model, start: dateFrom, end: dateTo })
      .then((t) => {
        if (!cancelled) setLoaded({ key, timeline: t, error: null })
      })
      .catch((err: unknown) => {
        if (!cancelled) setLoaded((prev) => ({ key, timeline: prev?.timeline ?? null, error: errorText(err) }))
      })
    return () => {
      cancelled = true
    }
  }, [stationKey, dateFrom, dateTo, model])
  const timeline = loaded?.timeline ?? null
  const timelineError = loaded?.error ?? null
  const loading = loaded?.key !== queryKey

  const stationName =
    stations.find((s) => String(s.station_key) === stationKey)?.station_name ?? timeline?.station_name ?? ''
  const alertPoints = useMemo(() => (timeline ? toAlertPoints(timeline) : []), [timeline])
  const thr = flip?.alert_threshold
  const view = `${stationKey}|${dateFrom}|${dateTo}`
  const pickedTime = picked?.view === view ? picked.time : null
  const onHourClick = useCallback((p: AlertV3Point) => setPicked({ view, time: p.target_time }), [view])

  return (
    <Stack gap="lg">
      <PageHeader
        title="Cảnh báo đổi trạng thái"
        description={`Cùng bài toán v1, giờ tới PM2.5 có ≥ ${thr == null ? '…' : count(thr)} µg/m³ không; mô hình mới chỉ học lúc trạng thái sắp đổi.`}
        actions={
          flip && (
            <Text size="xs" c="dimmed" className="tabular">
              Tập kiểm tra · {count(flip.n)} lượt dự báo, {count(flip.stations.length)} trạm
            </Text>
          )
        }
      />

      {error && <ErrorAlert title="Không tải được số liệu cảnh báo v3" message={error} />}
      {old && flip ? <Kpis old={old} flip={flip} /> : !error && <LoadingBlock height={60} />}

      <Tabs value={tab} onChange={setTab} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="compare">Ở giờ đổi trạng thái</Tabs.Tab>
          <Tabs.Tab value="timeline">Theo giờ</Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="compare" pt="md">
          {old && flip ? (
            <Panel
              title="Tỉ lệ đoán đúng ở giờ đổi trạng thái, và số giờ báo nhầm"
              description="Tập kiểm tra. Số in đậm: tốt nhất mỗi hàng."
            >
              <AlertV3SwitchTable old={old} flip={flip} />
            </Panel>
          ) : (
            !error && <LoadingBlock height={220} />
          )}
        </Tabs.Panel>

        <Tabs.Panel value="timeline" pt="md">
          <Panel busy={loading && timeline != null}>
            <Group justify="space-between" align="flex-end" gap="md" wrap="wrap" mb="md">
              <Group align="flex-end" gap="md" wrap="wrap">
                <Select
                  label="Trạm"
                  data={stations.map((s) => ({ value: String(s.station_key), label: s.station_name }))}
                  value={stationKey}
                  onChange={(v) => v && setStationKey(v)}
                  allowDeselect={false}
                  searchable
                  w={200}
                />
                <DateField
                  label="Từ ngày"
                  value={dateFrom}
                  min={timeline?.data_min}
                  max={dateTo || timeline?.data_max}
                  onChange={setDateFrom}
                />
                <DateField
                  label="Đến ngày"
                  value={dateTo}
                  min={dateFrom || timeline?.data_min}
                  max={timeline?.data_max}
                  onChange={setDateTo}
                />
              </Group>
              <SegmentedControl
                value={model}
                onChange={(v) => setModel(v as Model)}
                data={MODELS}
                aria-label="Mô hình hiển thị"
              />
            </Group>
            {timelineError ? (
              <EmptyState title="Không tải được diễn biến theo giờ" description={timelineError} />
            ) : timeline ? (
              timeline.series.length ? (
                <>
                  <AlertV3SwitchTimeline
                    points={timeline.series}
                    threshold={timeline.alert_threshold}
                    stationName={stationName}
                    modelLabel={timeline.model_label}
                    onHourClick={onHourClick}
                  />
                  <EpisodeEndNote station={Number(stationKey)} time={pickedTime} threshold={timeline.alert_threshold} />
                </>
              ) : (
                <EmptyState title="Không có giờ nào trong khoảng này" description="Chọn khoảng ngày khác trong tập kiểm tra." />
              )
            ) : (
              <LoadingBlock height={340} />
            )}
          </Panel>
        </Tabs.Panel>
      </Tabs>

      {old && flip && (
        <HowToRead
          items={[...readingNotes(old, flip), ...(episodeEnd ? [episodeEndNote(episodeEnd)] : [])]}
          footer={
            alertPoints.length > 0 && (
              <Anchor component="button" type="button" size="sm" mt="sm" onClick={() => setExplain(true)}>
                Xem từng bước mô hình quyết định, với một giờ thật của {stationName}
              </Anchor>
            )
          }
        />
      )}

      <ModelExplainer
        opened={explain}
        onClose={() => setExplain(false)}
        series={alertPoints}
        station={stationName}
        cutoff={old?.alert_cut ?? 0.5}
        variant={model === 'v3_flip' ? 'flip' : 'locked'}
        tauUp={flip?.tau_up ?? 0.5}
        tauDown={flip?.tau_down ?? 0.5}
      />
    </Stack>
  )
}
