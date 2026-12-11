import { Accordion, Grid, Group, SegmentedControl, Select, SimpleGrid, Stack, Tabs, Text, Tooltip } from '@mantine/core'
import { IconInfoCircle } from '@tabler/icons-react'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  STRIP_HORIZONS,
  fetchAlertV3Explanation,
  fetchAlertV3HorizonCurve,
  fetchAlertV3Horizons,
  fetchAlertV3Next24,
  fetchAlertV3Summary,
  type AlertV3Explanation,
  type AlertV3HorizonCurve as Curve,
  type AlertV3Horizons,
  type AlertV3Next24,
  type AlertV3Summary,
  type StripHorizon,
} from '../api/alerts'
import { fetchStations, type Station } from '../api/stations'
import { CompareStat, HowToRead } from '../components/AlertV3Common'
import { AlertV3Explainer } from '../components/AlertV3Explainer'
import { AlertV3HorizonCurve, HorizonCurveTable } from '../components/AlertV3HorizonCurve'
import { AlertV3HorizonScoreChart, ChangeHoursTable } from '../components/AlertV3HorizonScores'
import { AlertV3LevelMatrix } from '../components/AlertV3LevelMatrix'
import { LEVEL_COLORS, LEVEL_NAMES, LEVEL_RANGES } from '../components/AlertV3Levels'
import { AlertV3Next24Strip } from '../components/AlertV3Next24Strip'
import { ciText, count, fullHour, lastSureHorizon, pct, toneOf, toneOfCI, viDecimals } from '../components/AlertV3Utils'
import { DateField } from '../components/DateField'
import { PageHeader } from '../components/PageHeader'
import { Panel } from '../components/Panel'
import { Dot } from '../components/Pm25Badge'
import { EmptyState, ErrorAlert, LoadingBlock } from '../components/States'
import { fmtNum, fmtSigned } from '../format'
import { INK } from '../theme'

const HOURS = Array.from({ length: 24 }, (_, h) => ({ value: String(h).padStart(2, '0'), label: `${String(h).padStart(2, '0')}:00` }))

function errorText(err: unknown) {
  return err instanceof Error ? err.message : String(err)
}

function LevelLegend() {
  return (
    <Group gap="md" wrap="wrap">
      {LEVEL_NAMES.map((name, k) => (
        <Group key={name} gap={6} wrap="nowrap">
          <Dot color={LEVEL_COLORS[k]} size={10} />
          <Text size="xs">
            {name}{' '}
            <Text span inherit c="dimmed">
              {LEVEL_RANGES[k]}
            </Text>
          </Text>
        </Group>
      ))}
      <Text size="xs" c="dimmed">
        µg/m³
      </Text>
    </Group>
  )
}

// ---------------------------------------------------------------------------
// Tab 1: the next 24 hours for one station
// ---------------------------------------------------------------------------
type Explain = { opened: boolean; data: AlertV3Explanation | null }

function Next24Tab({ stations }: { stations: Station[] }) {
  const [stationKey, setStationKey] = useState('4')
  // null = the API's default origin for this station (fixed rule, see default_rule_vi).
  const [origin, setOrigin] = useState<string | null>(null)
  const [loaded, setLoaded] = useState<{ key: string; data: AlertV3Next24 | null; error: string | null } | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [explain, setExplain] = useState<Explain>({ opened: false, data: null })
  const request = useRef(0)

  const queryKey = `${stationKey}|${origin ?? ''}`
  useEffect(() => {
    let cancelled = false
    const key = `${stationKey}|${origin ?? ''}`
    fetchAlertV3Next24({ station: Number(stationKey), origin: origin ?? undefined })
      .then((d) => {
        if (cancelled) return
        setLoaded({ key, data: d, error: null })
        // A new strip: the picked cell and its explanation no longer apply.
        request.current += 1
        setPicked(null)
        setNote(null)
        setExplain((e) => ({ ...e, opened: false }))
      })
      .catch((err: unknown) => {
        if (!cancelled) setLoaded((prev) => ({ key, data: prev?.data ?? null, error: errorText(err) }))
      })
    return () => {
      cancelled = true
    }
  }, [stationKey, origin])
  const data = loaded?.data ?? null
  const loading = loaded?.key !== queryKey
  const shownOrigin = data?.origin_time ?? ''

  const setDay = (day: string) => setOrigin(`${day}T${shownOrigin.slice(11, 13) || '00'}:00`)
  const setHour = (hh: string | null) => hh && shownOrigin && setOrigin(`${shownOrigin.slice(0, 10)}T${hh}:00`)

  // Click a cell: an explained hour opens the side panel; any other hour shows the API's one-line reason.
  const pick = useCallback(
    (h: number) => {
      if (!data) return
      const ticket = ++request.current
      setPicked(h)
      setNote('Đang tải giải thích…')
      fetchAlertV3Explanation({ station: data.station_key, originTime: data.origin_time, horizon: h as StripHorizon })
        .then((res) => {
          if (ticket !== request.current) return
          if (res.available) {
            setExplain({ opened: true, data: res as AlertV3Explanation })
            // Smoothed strip: the explanation describes this horizon's own model, which may name another level.
            const cell = data.cells.find((c) => c.horizon_h === h)
            setNote(
              cell?.pred_level_raw != null && cell.pred_level != null && cell.pred_level_raw !== cell.pred_level
                ? `Ô +${h} giờ hiện mức ${LEVEL_NAMES[cell.pred_level]} sau khi làm mượt; mô hình riêng của tầm này báo ${LEVEL_NAMES[cell.pred_level_raw]}, và giải thích là cho mô hình đó.`
                : null,
            )
          } else {
            setExplain((e) => ({ ...e, opened: false }))
            setNote(viDecimals(res.message ?? 'Giờ này không có giải thích tính sẵn.'))
          }
        })
        .catch((err: unknown) => {
          if (ticket === request.current) setNote(errorText(err))
        })
    },
    [data],
  )

  const close = useCallback(() => {
    request.current += 1
    setExplain((e) => ({ ...e, opened: false }))
    setPicked(null)
    setNote(null)
  }, [])

  const explained = data?.cells.filter((c) => c.has_explanation).length ?? 0
  return (
    <Stack gap="md">
      <Panel busy={loading && data != null}>
        <Group align="flex-end" gap="md" wrap="wrap" mb="md">
          <Select
            label="Trạm"
            data={stations.map((s) => ({ value: String(s.station_key), label: s.station_name }))}
            value={stationKey}
            onChange={(v) => {
              if (!v) return
              setStationKey(v)
              setOrigin(null)
            }}
            allowDeselect={false}
            searchable
            w={180}
          />
          <DateField
            label="Ngày gốc"
            value={shownOrigin.slice(0, 10)}
            min={data?.data_min.slice(0, 10)}
            max={data?.data_max.slice(0, 10)}
            onChange={setDay}
          />
          <Select label="Giờ gốc" data={HOURS} value={shownOrigin.slice(11, 13) || null} onChange={setHour} w={110} allowDeselect={false} />
          {data?.origin_is_default && (
            <Tooltip label={data.default_rule_vi} multiline w={320} withArrow>
              <Group gap={4} wrap="nowrap" pb={8} style={{ cursor: 'help' }}>
                <IconInfoCircle size={16} stroke={1.6} color={INK.muted} />
                <Text size="xs" c="dimmed">
                  Giờ mặc định theo luật cố định
                </Text>
              </Group>
            </Tooltip>
          )}
        </Group>
        {loaded?.error ? (
          <EmptyState title="Không tải được dự báo cả ngày" description={loaded.error} />
        ) : data ? (
          <Stack gap="sm">
            <Text size="sm">
              <b>{data.station_name}</b>, giờ gốc {fullHour(data.origin_time)}: PM2.5 {fmtNum(data.pm25_at_origin, 0)} µg/m³
              {data.current_level_vi && <> (mức {data.current_level_vi})</>}. Mỗi ô là mức báo trước cho giờ đó, chỉ dùng
              dữ liệu đến giờ gốc.
            </Text>
            <AlertV3Next24Strip data={data} selected={picked} onPick={pick} />
            <LevelLegend />
            <Text size="sm" c={note ? INK.primary : 'dimmed'} lineClamp={2}>
              {note ??
                (data.cells.some((c) => c.available)
                  ? `Bấm một ô để xem vì sao mô hình báo mức đó · ${explained}/8 ô có giải thích (chỉ ô mà mô hình riêng của tầm đó báo Cam hoặc Đỏ).`
                  : 'Giờ gốc này không có dự báo nào (ngoài tập kiểm tra hoặc thiếu số đo).')}
            </Text>
          </Stack>
        ) : (
          <LoadingBlock height={200} />
        )}
      </Panel>
      <AlertV3Explainer opened={explain.opened} data={explain.data} onClose={close} />
    </Stack>
  )
}

// ---------------------------------------------------------------------------
// Tab 2: accuracy by horizon
// ---------------------------------------------------------------------------
function Kpis({ summary }: { summary: AlertV3Summary }) {
  const m = summary.model.levels
  const p = summary.persistence.levels
  if (!m || !p) return null
  const macro = ((m.macro_f1 ?? 0) - (p.macro_f1 ?? 0)) * 100
  const red = ((m.f1_red ?? 0) - (p.f1_red ?? 0)) * 100
  const kappa = (m.kappa_qw ?? 0) - (p.kappa_qw ?? 0)
  const ci = summary.delta_ci ?? {}
  return (
    <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
      <CompareStat
        label={`Macro-F1 (4 mức), +${summary.horizon_h} giờ`}
        value={pct(m.macro_f1)}
        baseName="persistence"
        baseValue={pct(p.macro_f1)}
        delta={`${fmtSigned(macro)} điểm`}
        tone={toneOfCI(ci.macro_f1, true, toneOf(macro, true, 0.5))}
        ci={ciText(ci.macro_f1, 100, 1, 'điểm')}
      />
      <CompareStat
        label={`F1 mức Đỏ, +${summary.horizon_h} giờ`}
        value={pct(m.f1_red)}
        baseName="persistence"
        baseValue={pct(p.f1_red)}
        delta={`${fmtSigned(red)} điểm`}
        tone={toneOfCI(ci.f1_red, true, toneOf(red, true, 0.5))}
        ci={ciText(ci.f1_red, 100, 1, 'điểm')}
      />
      <CompareStat
        label={`Kappa (trọng số bậc hai), +${summary.horizon_h} giờ`}
        value={fmtNum(m.kappa_qw, 3)}
        baseName="persistence"
        baseValue={fmtNum(p.kappa_qw, 3)}
        delta={fmtSigned(kappa, 3)}
        tone={toneOfCI(ci.kappa_qw, true, toneOf(kappa, true, 0.005))}
        ci={ciText(ci.kappa_qw, 1, 3)}
      />
    </SimpleGrid>
  )
}

function AccuracyTab({ horizons, error }: { horizons: AlertV3Horizons | null; error: string | null }) {
  const [selected, setSelected] = useState<StripHorizon>(24)
  const [summaries, setSummaries] = useState<Partial<Record<number, AlertV3Summary>>>({})
  const [summaryError, setSummaryError] = useState<string | null>(null)

  useEffect(() => {
    if (summaries[selected]) return
    let cancelled = false
    fetchAlertV3Summary(selected)
      .then((s) => {
        if (!cancelled) setSummaries((prev) => ({ ...prev, [s.horizon_h]: s }))
      })
      .catch((err: unknown) => {
        if (!cancelled) setSummaryError(errorText(err))
      })
    return () => {
      cancelled = true
    }
  }, [selected, summaries])
  const summary = summaries[selected]

  if (error) return <EmptyState title="Không tải được số liệu theo tầm báo" description={error} />
  return (
    <Stack gap="md">
      <Group justify="space-between" align="center" wrap="wrap">
        <SegmentedControl
          value={String(selected)}
          onChange={(v) => setSelected(Number(v) as StripHorizon)}
          data={STRIP_HORIZONS.map((h) => ({ value: String(h), label: `+${h} giờ` }))}
          size="xs"
        />
        <Text size="xs" c="dimmed">
          Chọn tầm để xem 3 chỉ số và ma trận bên dưới
        </Text>
      </Group>
      {summaryError ? (
        <ErrorAlert title="Không tải được số liệu của tầm này" message={summaryError} />
      ) : summary ? (
        <Kpis summary={summary} />
      ) : (
        <LoadingBlock height={96} />
      )}
      <Grid gap="md" align="stretch">
        <Grid.Col span={{ base: 12, lg: 7 }}>
          <Panel title="Macro-F1 theo tầm báo" description="Tập kiểm tra 07–12/2016; dải xanh: KTC 95% của phần hơn persistence" h="100%">
            {horizons ? (
              <>
                <AlertV3HorizonScoreChart data={horizons} height={230} />
                <ChangeHoursTable data={horizons} />
              </>
            ) : (
              <LoadingBlock height={360} />
            )}
          </Panel>
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 5 }}>
          {summary?.model.levels ? (
            <Panel title={`Mức thực tế và mức mô hình báo, +${selected} giờ`} description={summary.model_label} h="100%">
              <AlertV3LevelMatrix levels={summary.model.levels} />
              <Text size="xs" c="dimmed" mt="sm">
                % tính trong hàng; số đậm: đoán đúng mức.
              </Text>
            </Panel>
          ) : (
            <LoadingBlock height={300} />
          )}
        </Grid.Col>
      </Grid>
    </Stack>
  )
}

// ---------------------------------------------------------------------------
// Tab 3: how far ahead the model still beats the simple rules
// ---------------------------------------------------------------------------
function LimitTab({ curve, error }: { curve: Curve | null; error: string | null }) {
  if (error) return <EmptyState title="Không tải được đường giới hạn tầm báo" description={error} />
  if (!curve) return <LoadingBlock height={340} />
  const sure = lastSureHorizon(curve)
  // Horizons past the end whose interval is above 0 again: say so, the edge is not sharp.
  const again = curve.points
    .filter(
      (p) =>
        p.mode === curve.product_mode &&
        p.gap_positive &&
        curve.gap_end_horizon != null &&
        p.horizon_h > curve.gap_end_horizon,
    )
    .map((p) => p.horizon_h)
  return (
    <Panel
      title="Chênh F1 giữa mô hình và mốc đơn giản mạnh nhất, theo tầm báo"
      description={
        <Text span inherit c={INK.primary} fw={500}>
          {sure != null && `Mô hình hơn mốc chắc chắn đến ${sure} giờ`}
          {curve.gap_end_horizon != null && `; ở ${curve.gap_end_horizon} giờ thì không: ${curve.gap_end_sentence_vi}.`}
          {again.length > 0 && ` Sau đó lại hơn chắc chắn ở ${again.join(', ')} giờ: ranh giới không sắc nét.`}
        </Text>
      }
    >
      <AlertV3HorizonCurve curve={curve} />
      <Accordion variant="default" mt="sm" chevronPosition="left">
        <Accordion.Item value="table" style={{ borderBottom: 0 }}>
          <Accordion.Control px={0}>
            <Text size="sm" fw={500}>
              Bảng số
            </Text>
          </Accordion.Control>
          <Accordion.Panel>
            <HorizonCurveTable curve={curve} />
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Panel>
  )
}

/** " Nếu dữ liệu trạm gác cũ 3/6/12 giờ …": share of the gain left, from the validation staleness check. */
function lagText(horizons: AlertV3Horizons): string {
  const s = horizons.sentinel_lag_gain_share ?? {}
  const parts = ['3', '6', '12']
    .filter((k) => s[k] != null)
    .map((k) => `cũ ${k} giờ còn ${Math.round(Math.max(0, s[k]) * 100)}%`)
  if (!parts.length || horizons.sentinel_lag_horizon_h == null) return ''
  return ` Kiểm tra trên validation ở tầm ${horizons.sentinel_lag_horizon_h} giờ: nếu dữ liệu trạm gác ${parts.join(', ')} phần hơn.`
}

/** One line on the sentinel group (H3a) and why its gain is an upper bound. */
function sentinelNote(horizons: AlertV3Horizons): ReactNode {
  // Only once the validation choice exists (horizons/sentinel_ablation/decision.json).
  const m = horizons.feature_set_val_macro_f1_mean ?? {}
  if (m.base == null || m.sentinel == null) return null
  const val = ` (macro-F1 trung bình trên validation: không trạm gác ${pct(m.base)}, có trạm gác ${pct(m.sentinel)})`
  return (
    <>
      <b>Trạm gác ngoài Bắc Kinh</b>: thời tiết lúc t ở 7 điểm cách 110–555 km (Trương Gia Khẩu, Bảo Định, Thiên Tân,
      Thừa Đức, Hohhot, Erenhot, Thạch Gia Trang). Dải 24 giờ {horizons.feature_set === 'sentinel' ? 'có' : 'không'} dùng
      nhóm này, chọn trên validation{val}. Đây là số tái phân tích ERA5, đã ngấm một phần quan trắc sau t (cửa sổ 12 giờ),
      nên phần hơn nhờ trạm gác là mức trần cho bản chạy thời gian thực.{lagText(horizons)}
    </>
  )
}

function stripNotes(horizons: AlertV3Horizons | null): ReactNode[] {
  const shown = horizons?.display_variant === 'smoothed' ? 'bản làm mượt' : 'bản thô'
  const mean = horizons?.val_macro_f1_mean ?? {}
  return [
    <>
      Các mốc <b>Xanh &lt; 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115</b> vốn dành cho trung bình 24 giờ; ở đây áp cho từng giờ
      nên nhiễu hơn, không phải mức AQI chính thức.
    </>,
    <>
      Mỗi tầm (+3, +6, …, +24 giờ) có một mô hình riêng, cùng bộ đặc trưng, chỉ dùng dữ liệu đến giờ gốc. F1 cảnh báo
      nhị phân ở +3 và +6 giờ đã có ở bản cũ (v1), không phải cái mới; cái mới là dải 4 mức cho cả ngày tới.
    </>,
    <>
      <b>Persistence</b> giữ nguyên mức của giờ gốc. Ở <b>giờ đổi mức</b> (mức thực tế lúc t+h khác mức lúc t) nó luôn sai
      theo cách tính, nên phép so chính là macro-F1 và kappa trên mọi giờ, kèm khoảng tin cậy 95% (bootstrap khối theo
      ngày). Khoảng chứa 0 thì ghi "chưa chắc khác".
    </>,
    horizons ? (
      <>
        {viDecimals(horizons.smoothing_rule_vi)} Web đang dùng <b>{shown}</b>
        {mean.raw != null && mean.smoothed != null && (
          <>
            {' '}
            (macro-F1 trung bình trên validation: thô {pct(mean.raw)}, làm mượt {pct(mean.smoothed)})
          </>
        )}
        .
      </>
    ) : null,
    horizons ? sentinelNote(horizons) : null,
    <>
      <b>Giải thích một ô</b>: mỗi thanh là số điểm % mà khả năng báo đổi đi nếu nhóm yếu tố đó như một giờ bình thường
      cùng trạm, cùng mùa. Chỉ tính sẵn cho giờ của tập kiểm tra mà mô hình của tầm đó báo Cam hoặc Đỏ; ô khác hiện một
      dòng lý do.
    </>,
  ].filter(Boolean)
}

export function ForecastLevelsPage() {
  const [tab, setTab] = useState<string | null>('next24')
  const [stations, setStations] = useState<Station[]>([])
  const [horizons, setHorizons] = useState<AlertV3Horizons | null>(null)
  const [horizonsError, setHorizonsError] = useState<string | null>(null)
  const [curve, setCurve] = useState<Curve | null>(null)
  const [curveError, setCurveError] = useState<string | null>(null)

  useEffect(() => {
    fetchStations()
      .then(setStations)
      .catch(() => setStations([]))
    fetchAlertV3Horizons()
      .then(setHorizons)
      .catch((err: unknown) => setHorizonsError(errorText(err)))
    fetchAlertV3HorizonCurve()
      .then(setCurve)
      .catch((err: unknown) => setCurveError(errorText(err)))
  }, [])

  const notes =
    tab === 'limit' ? (curve ? [curve.metric, curve.rule_vi, ...curve.notes].map(viDecimals) : []) : stripNotes(horizons)
  const n = horizons?.horizons[0]?.n

  return (
    <Stack gap="lg">
      <PageHeader
        title="Báo trước cả ngày tới"
        description="PM2.5 sẽ ở mức Xanh, Vàng, Cam hay Đỏ sau 3, 6, …, 24 giờ, cho từng trạm."
        actions={
          n != null && (
            <Text size="xs" c="dimmed" className="tabular">
              Tập kiểm tra 07–12/2016 · {count(n)} lượt dự báo mỗi tầm
            </Text>
          )
        }
      />
      {horizonsError && tab !== 'accuracy' && (
        <ErrorAlert title="Không tải được số liệu theo tầm báo" message={horizonsError} />
      )}

      <Tabs value={tab} onChange={setTab} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="next24">24 giờ tới</Tabs.Tab>
          <Tabs.Tab value="accuracy">Độ chính xác theo tầm</Tabs.Tab>
          <Tabs.Tab value="limit">Giới hạn tầm báo</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="next24" pt="md">
          <Next24Tab stations={stations} />
        </Tabs.Panel>
        <Tabs.Panel value="accuracy" pt="md">
          <AccuracyTab horizons={horizons} error={horizonsError} />
        </Tabs.Panel>
        <Tabs.Panel value="limit" pt="md">
          <LimitTab curve={curve} error={curveError} />
        </Tabs.Panel>
      </Tabs>

      {notes.length > 0 && <HowToRead items={notes} />}
    </Stack>
  )
}
