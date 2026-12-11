import { Group, SegmentedControl, Select, Stack, Tabs } from '@mantine/core'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  fetchPolicyOverview,
  fetchPolicyStations,
  fetchPolicyTrends,
  type PolicyOverviewResponse,
  type PolicyTrendsResponse,
  type StationAuditRow,
} from '../api/policy'
import { fetchStations, type Station } from '../api/stations'
import { HowToRead } from '../components/AlertV3Common'
import { PageHeader } from '../components/PageHeader'
import { Panel } from '../components/Panel'
import { PolicyCheck } from '../components/PolicyCheck'
import { PolicyMonthlyChart } from '../components/PolicyMonthlyChart'
import { PolicyScorecardChart, type ScoreItem } from '../components/PolicyScorecardChart'
import { CITY, orderPollutants, polLabel, scopeFigures, span } from '../components/PolicyShared'
import { PolicyStationChart, PolicyStationTable } from '../components/PolicyStationChart'
import { PolicySummary } from '../components/PolicySummary'
import { PolicyWhatIf } from '../components/PolicyWhatIf'
import { Recommendations } from '../components/Recommendations'
import { ErrorAlert, LoadingBlock } from '../components/States'

function errorText(err: unknown) {
  return err instanceof Error ? err.message : String(err)
}

/** "5-fold 14-day contiguous block-grouped CV …" → { folds: 5, days: 14 } */
function cvParts(protocol: string) {
  const m = /(\d+)-fold\s+(\d+)-day/i.exec(protocol)
  return m ? { folds: Number(m[1]), days: Number(m[2]) } : null
}

function notes(overview: PolicyOverviewResponse, stationCount: number): ReactNode[] {
  const cv = cvParts(overview.cv_protocol)
  return [
    <>
      <b>Cách trừ thời tiết.</b> Một mô hình học máy học nồng độ chỉ từ thời tiết và lịch ({overview.feature_count} biến:
      nhiệt độ, độ ẩm, gió, mưa, độ cao lớp trộn không khí, giờ, thứ, mùa…). Rồi mỗi giờ được tính lại nhiều lần với thời
      tiết lấy từ cùng thời điểm trong năm của các năm khác, và lấy trung bình. Phần còn thay đổi qua các năm không do thời
      tiết, chủ yếu do phát thải.
    </>,
    ...(overview.zero_pollutant_or_edgar_in_features
      ? [
          <>
            <b>Mô hình không nhìn đáp án.</b> Đầu vào không có số đo ô nhiễm của các giờ trước, cũng không có số kiểm kê phát
            thải. Vì vậy EDGAR và MEIC ở tab “Kiểm chứng” là phép so độc lập.
          </>,
        ]
      : []),
    cv ? (
      <>
        <b>Cách chấm mô hình.</b> Dữ liệu được cắt thành từng khối {cv.days} ngày liền nhau rồi chia thành {cv.folds} phần.
        Mỗi lần mô hình học trên {cv.folds - 1} phần và được chấm trên phần còn lại, nên không dựa được vào các giờ sát bên.
        R² ở tab “Kiểm chứng” tính theo cách này.
      </>
    ) : (
      <>
        <b>Cách chấm mô hình.</b> {overview.cv_protocol}.
      </>
    ),
    <>
      <b>Nếu thời tiết khác.</b> Giữ mức phát thải của năm A, cho gặp đúng thời tiết từng giờ của năm B. Ô trên đường chéo
      của bảng là số đo thực.
    </>,
    <>
      <b>Nguồn số liệu.</b> Số đo {stationCount} trạm (UCI, BMEMC); thời tiết ERA5 qua Open-Meteo; đường đi khối khí HYSPLIT;
      kiểm kê phát thải EDGAR HTAP v3 và MEIC; số đối chiếu từ Vu et al. (2019, ACP).
    </>,
    <>
      <b>Giới hạn.</b> Đường đã trừ thời tiết cho thấy mọi thay đổi không do các yếu tố thời tiết đã đo. Nó không tách được
      phần nào do nhà máy, xe cộ hay sưởi than.
    </>,
  ]
}

export function PolicyAuditPage() {
  const [overview, setOverview] = useState<PolicyOverviewResponse | null>(null)
  const [stations, setStations] = useState<Station[]>([])
  const [error, setError] = useState<string | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [pollutant, setPollutant] = useState('PM2.5')
  const [stationKey, setStationKey] = useState(CITY)
  const [tab, setTab] = useState<string | null>('month')

  // Last answer, tagged with its query: "busy" while the tag differs from the current query.
  const [trends, setTrends] = useState<{ key: string; data: PolicyTrendsResponse } | null>(null)
  // Station rows per pollutant (they do not depend on the scope), fetched once each.
  const [audits, setAudits] = useState<Record<string, StationAuditRow[]>>({})
  const requested = useRef(new Set<string>())

  useEffect(() => {
    let alive = true
    Promise.all([fetchPolicyOverview(), fetchStations()])
      .then(([ov, st]) => {
        if (!alive) return
        setOverview(ov)
        setStations(st)
      })
      .catch((err: unknown) => alive && setError(errorText(err)))
    return () => {
      alive = false
    }
  }, [])

  const trendKey = `${pollutant}|${stationKey}`
  useEffect(() => {
    let alive = true
    const key = `${pollutant}|${stationKey}`
    fetchPolicyTrends(pollutant, Number(stationKey))
      .then((data) => alive && setTrends({ key, data }))
      .catch((err: unknown) => alive && setLoadError(errorText(err)))
    return () => {
      alive = false
    }
  }, [pollutant, stationKey])

  // The chosen pollutant always; every pollutant once a single station is in scope ("6 chất").
  useEffect(() => {
    if (!overview) return
    const wanted = stationKey === CITY ? [pollutant] : overview.pollutants
    for (const p of wanted) {
      if (requested.current.has(p)) continue
      requested.current.add(p)
      fetchPolicyStations(p)
        .then((res) => setAudits((prev) => ({ ...prev, [p]: res.stations })))
        .catch((err: unknown) => {
          requested.current.delete(p)
          setLoadError(errorText(err))
        })
    }
  }, [overview, pollutant, stationKey])

  const scopeOptions = useMemo(
    () => [
      { value: CITY, label: `Toàn Bắc Kinh (${stations.length} trạm)` },
      ...stations.map((s) => ({ value: String(s.station_key), label: `${s.station_name} (${s.district})` })),
    ],
    [stations],
  )

  const pollutants = useMemo(() => (overview ? orderPollutants(overview.pollutants) : []), [overview])

  // "6 chất": the city scorecard, or the chosen station's rows (the paper only has city figures).
  const scoreItems = useMemo<ScoreItem[] | null>(() => {
    if (!overview) return null
    const items: ScoreItem[] = []
    for (const p of pollutants) {
      const card = overview.scorecard.find((s) => s.pollutant === p)
      if (stationKey === CITY) {
        if (!card) continue
        items.push({
          pollutant: p,
          obsPct: card.obs_pct_change_2013_2017,
          normPct: card.norm_pct_change_2013_2017,
          paperPct: card.vu_2019_pct_change,
          slope: card.theil_sen_slope_per_year,
        })
        continue
      }
      const rows = audits[p]
      if (!rows) return null
      const row = rows.find((r) => String(r.station_key) === stationKey)
      if (!row) continue
      items.push({
        pollutant: p,
        obsPct: row.obs_pct_change_2013_2017,
        normPct: row.norm_pct_change_2013_2017,
        paperPct: card?.vu_2019_pct_change ?? null,
        slope: null,
      })
    }
    return items
  }, [overview, pollutants, audits, stationKey])

  if (error) return <ErrorAlert title="Không tải được dữ liệu đánh giá chính sách" message={error} />
  if (!overview) return <LoadingBlock height={360} />

  const { first, last } = span(overview)
  const pol = polLabel(pollutant)
  const isCity = stationKey === CITY
  const station = isCity ? null : (stations.find((s) => String(s.station_key) === stationKey) ?? null)
  const scopeName = station ? `trạm ${station.station_name}` : 'toàn Bắc Kinh'
  const rows = audits[pollutant]
  const figures = scopeFigures(overview, pollutant, stationKey, rows)
  const cityPct = overview.scorecard.find((s) => s.pollutant === pollutant)?.norm_pct_change_2013_2017 ?? null
  const trendBusy = trends != null && trends.key !== trendKey

  return (
    <Stack gap="lg">
      <PageHeader
        title="Đánh giá chính sách"
        description={
          <span style={{ display: 'block', maxWidth: 470 }}>
            Kế hoạch khí sạch Bắc Kinh {first}–{last}: ô nhiễm thay đổi bao nhiêu khi đã trừ phần do thời tiết?
          </span>
        }
        actions={
          <Group gap="sm" wrap="wrap">
            <SegmentedControl
              aria-label="Chất ô nhiễm"
              value={pollutant}
              onChange={setPollutant}
              data={pollutants.map((p) => ({ value: p, label: polLabel(p) }))}
            />
            <Select
              aria-label="Phạm vi"
              value={stationKey}
              onChange={(v) => v && setStationKey(v)}
              data={scopeOptions}
              allowDeselect={false}
              w={230}
            />
          </Group>
        }
      />

      {loadError && <ErrorAlert title="Không tải được một phần số liệu" message={loadError} />}

      {figures ? (
        <PolicySummary
          pollutant={pollutant}
          figures={figures}
          station={station?.station_name ?? null}
          first={first}
          last={last}
        />
      ) : (
        <LoadingBlock height={90} />
      )}

      <Tabs value={tab} onChange={setTab} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="month">Theo tháng</Tabs.Tab>
          <Tabs.Tab value="pollutants">{pollutants.length} chất</Tabs.Tab>
          <Tabs.Tab value="whatif">Nếu thời tiết khác</Tabs.Tab>
          <Tabs.Tab value="stations">Theo trạm</Tabs.Tab>
          <Tabs.Tab value="check">Kiểm chứng</Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="month" pt="md">
          {trends ? (
            <Panel
              title={`${pol} trung bình hằng tháng, ${scopeName}`}
              description="Khoảng cách giữa đường xám và đường xanh là phần do thời tiết của tháng đó; đường đậm bỏ thêm nhịp mùa để thấy xu hướng."
              busy={trendBusy}
            >
              <PolicyMonthlyChart monthly={trends.data.monthly} pollutant={trends.data.pollutant} scope={scopeName} />
            </Panel>
          ) : (
            <LoadingBlock height={340} />
          )}
        </Tabs.Panel>

        <Tabs.Panel value="pollutants" pt="md">
          {scoreItems ? (
            <Panel
              title={`% thay đổi ${first} → ${last} của ${pollutants.length} chất, ${scopeName}`}
              description={
                isCity
                  ? 'Dưới 0 là giảm. Số dưới tên chất là thay đổi đã trừ thời tiết.'
                  : 'Dưới 0 là giảm. Số dưới tên chất là thay đổi đã trừ thời tiết; bài báo chỉ có số toàn Bắc Kinh.'
              }
            >
              <PolicyScorecardChart
                items={scoreItems}
                selected={pollutant}
                paperName={isCity ? 'Bài báo Vu et al. 2019' : 'Bài báo Vu et al. 2019 (toàn Bắc Kinh)'}
              />
            </Panel>
          ) : (
            <LoadingBlock height={340} />
          )}
        </Tabs.Panel>

        <Tabs.Panel value="whatif" pt="md">
          <PolicyWhatIf
            overview={overview}
            pollutant={pollutant}
            stationKey={stationKey}
            stationName={station?.station_name ?? null}
            onPollutant={setPollutant}
          />
        </Tabs.Panel>

        <Tabs.Panel value="stations" pt="md">
          {rows ? (
            <Panel
              title={`% thay đổi ${pol} từ ${first} đến ${last} ở ${rows.length} trạm`}
              description="Số cạnh tên trạm là thay đổi đã trừ thời tiết, xếp từ thấp đến cao; vạch dọc là mức của toàn Bắc Kinh."
            >
              <PolicyStationChart rows={rows} pollutant={pollutant} selectedKey={station ? stationKey : null} cityPct={cityPct} />
              <PolicyStationTable rows={rows} pollutant={pollutant} selectedKey={station ? stationKey : null} />
            </Panel>
          ) : (
            <LoadingBlock height={380} />
          )}
        </Tabs.Panel>

        <Tabs.Panel value="check" pt="md">
          {trends ? (
            <PolicyCheck annual={trends.data.annual} ablation={overview.ablation} pollutant={trends.data.pollutant} />
          ) : (
            <LoadingBlock height={340} />
          )}
        </Tabs.Panel>
      </Tabs>

      <Recommendations page="chinh-sach" />

      <HowToRead items={notes(overview, stations.length)} />
    </Stack>
  )
}
