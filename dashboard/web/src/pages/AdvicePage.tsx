// Lời khuyên sức khỏe: tomorrow's safe hours and advice for one group of people.
// Route /loi-khuyen. Numbers: /api/advice/{groups,safe-hours} (scripts/run_advice.py).
import {
  Accordion,
  Group,
  List,
  Paper,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Tooltip,
} from '@mantine/core'
import { IconInfoCircle } from '@tabler/icons-react'
import { useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { GROUP_KEYS, type AdviceGroup, type AdviceGroups, type CI, type GroupKey } from '../api/advice'
import { HowToRead } from '../components/AlertV3Common'
import { count, pct, TIP_EVENTS, TONE, toneOfCI } from '../components/AlertV3Utils'
import { DateField } from '../components/DateField'
import { PageHeader } from '../components/PageHeader'
import { Panel } from '../components/Panel'
import { ReviewBadge, SafeHoursView } from '../components/SafeHours'
import { GROUP_SHORT, asDelta, dayText, isGroupKey, useAdviceGroups, useSafeHours } from '../components/adviceShared'
import { EmptyState, ErrorAlert, LoadingBlock } from '../components/States'
import { fmtNum, fmtSigned } from '../format'
import { INK } from '../theme'

const MAIN_BASELINE = 'persistence_now'

function ciRange(c: CI | null | undefined, digits = 1) {
  if (!c || c.ci[0] == null || c.ci[1] == null) return null
  return `KTC 95%: ${pct(c.ci[0], digits)}–${pct(c.ci[1], digits)}`
}

/** A share in a table cell; its 95% interval in a tooltip (hover or focus). */
function Share({ c, digits = 1 }: { c: CI | null | undefined; digits?: number }) {
  const range = ciRange(c, digits)
  const text = c?.point != null ? pct(c.point, digits) : '—'
  if (!range) return <>{text}</>
  return (
    <Tooltip label={range} events={TIP_EVENTS}>
      <Text span inherit tabIndex={0} style={{ borderBottom: `1px dotted ${INK.axis}`, cursor: 'help' }}>
        {text}
      </Text>
    </Tooltip>
  )
}

function points(c: CI | null | undefined) {
  return c?.point != null ? `${fmtSigned(c.point * 100, 1)} điểm` : '—'
}

function ciPoints(c: CI | null | undefined) {
  if (!c || c.ci[0] == null || c.ci[1] == null) return '—'
  return `${fmtSigned(c.ci[0] * 100, 1)} … ${fmtSigned(c.ci[1] * 100, 1)} điểm`
}

// ---------------------------------------------------------------------------
// KPIs: test reliability of the safe windows for this group vs the simple rule
// ---------------------------------------------------------------------------
function Kpis({ doc, group }: { doc: AdviceGroups; group: AdviceGroup }) {
  const w = group.windows[doc.primary_truth]
  const m = w.methods.model
  const b = w.methods[MAIN_BASELINE]
  const pair = w.pairs[MAIN_BASELINE]
  const base = doc.baselines.find((x) => x.key === MAIN_BASELINE)?.label_vi ?? MAIN_BASELINE
  const tiles: { label: string; metric: string }[] = [
    { label: 'Báo "an toàn" thì đúng', metric: 'safe_reliability' },
    { label: 'Giờ an toàn thật được tìm ra', metric: 'safe_found' },
    { label: 'Giờ xấu được báo trước', metric: 'recall' },
  ]
  return (
    <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
      {tiles.map((t) => {
        const tone = TONE[toneOfCI(asDelta(pair[t.metric]), true, 'same')]
        const tip = `Mô hình ${pct(m[t.metric]?.point)} (${ciRange(m[t.metric]) ?? 'không có KTC'}); ${base} ${pct(
          b[t.metric]?.point,
        )}; chênh ${points(pair[t.metric])}, KTC 95%: ${ciPoints(pair[t.metric])}.`
        return (
          <Tooltip key={t.metric} label={tip} multiline w={300} events={TIP_EVENTS}>
            <Paper withBorder px="lg" py="md" tabIndex={0} aria-label={`${t.label}: ${pct(m[t.metric]?.point)}. ${tip}`}>
              <Text size="xs" c="dimmed" fw={500}>
                {t.label}
              </Text>
              <Text fz={26} fw={650} lh={1.1} mt={6}>
                {pct(m[t.metric]?.point)}
              </Text>
              <Group gap={6} mt={8} wrap="nowrap">
                <tone.Icon size={16} stroke={2} color={tone.color} aria-hidden style={{ flex: 'none' }} />
                <Text size="xs" c="dimmed">
                  {tone.word} cách {base}
                </Text>
              </Group>
            </Paper>
          </Tooltip>
        )
      })}
    </SimpleGrid>
  )
}

// ---------------------------------------------------------------------------
// Tables: all groups, the baselines, every horizon
// ---------------------------------------------------------------------------
function GroupsTable({ doc }: { doc: AdviceGroups }) {
  return (
    <Table.ScrollContainer minWidth={640}>
      <Table>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Nhóm</Table.Th>
            <Table.Th>Không an toàn khi</Table.Th>
            <Table.Th>Giờ xấu báo trước</Table.Th>
            <Table.Th>Giờ an toàn bị báo nhầm</Table.Th>
            <Table.Th>Giờ an toàn tìm ra</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {doc.groups.map((g) => {
            const all = g.test.find((r) => r.horizon_h === 'all')
            const w = g.windows[doc.primary_truth].methods.model
            return (
              <Table.Tr key={g.key}>
                <Table.Td fw={600}>{g.label_vi}</Table.Td>
                <Table.Td>{g.band_vi}</Table.Td>
                <Table.Td className="tabular">
                  <Share c={all?.recall} />
                </Table.Td>
                <Table.Td className="tabular">
                  <Share c={all?.false_alarm_rate} />
                </Table.Td>
                <Table.Td className="tabular">
                  <Share c={w.safe_found} />
                </Table.Td>
              </Table.Tr>
            )
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}

function BaselineTable({ doc, group }: { doc: AdviceGroups; group: AdviceGroup }) {
  const w = group.windows[doc.primary_truth]
  const rows = [{ key: 'model', label: 'Mô hình' }, ...doc.baselines.map((b) => ({ key: b.key, label: b.label_vi }))]
  return (
    <Table.ScrollContainer minWidth={600}>
      <Table>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Cách báo</Table.Th>
            <Table.Th>Báo "an toàn" thì đúng</Table.Th>
            <Table.Th>Giờ an toàn tìm ra</Table.Th>
            <Table.Th>Giờ xấu báo trước</Table.Th>
            <Table.Th>Giờ an toàn mỗi ngày</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map((r) => {
            const m = w.methods[r.key]
            const mg = w.merged[r.key]
            return (
              <Table.Tr key={r.key}>
                <Table.Td fw={r.key === 'model' ? 600 : 400}>{r.label}</Table.Td>
                <Table.Td className="tabular">
                  <Share c={m.safe_reliability} />
                </Table.Td>
                <Table.Td className="tabular">
                  <Share c={m.safe_found} />
                </Table.Td>
                <Table.Td className="tabular">
                  <Share c={m.recall} />
                </Table.Td>
                <Table.Td className="tabular">{fmtNum(mg?.mean_safe_hours_called_per_day, 1)} giờ</Table.Td>
              </Table.Tr>
            )
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}

function HorizonTable({ group }: { group: AdviceGroup }) {
  return (
    <Table.ScrollContainer minWidth={560}>
      <Table>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Tầm báo</Table.Th>
            <Table.Th>Giờ xấu báo trước</Table.Th>
            <Table.Th>Báo xấu thì đúng</Table.Th>
            <Table.Th>Giờ an toàn bị báo nhầm</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {group.test
            .filter((r) => r.horizon_h !== 'all')
            .map((r) => {
              const short =
                group.recall_target != null && r.recall?.point != null && r.recall.point < group.recall_target
              return (
                <Table.Tr key={r.horizon_h}>
                  <Table.Td className="tabular">+{r.horizon_h} giờ</Table.Td>
                  <Table.Td className="tabular" fw={short ? 600 : 400}>
                    <Share c={r.recall} />
                    {short && ` · dưới mục tiêu ${pct(group.recall_target, 0)}`}
                  </Table.Td>
                  <Table.Td className="tabular">
                    <Share c={r.precision} />
                  </Table.Td>
                  <Table.Td className="tabular">
                    <Share c={r.false_alarm_rate} />
                  </Table.Td>
                </Table.Tr>
              )
            })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}

// ---------------------------------------------------------------------------
// Cách đọc
// ---------------------------------------------------------------------------
function notes(doc: AdviceGroups, group: AdviceGroup): ReactNode[] {
  const reps = doc.bootstrap.reps
  const w = group.windows[doc.primary_truth]
  const truthSafe = w.share_truly_safe?.point
  return [
    <>
      <b>Nhóm và ngưỡng</b> (định trước khi xem số):
      <List size="sm" mt={4} spacing={2}>
        {doc.groups.map((g) => (
          <List.Item key={g.key}>
            {g.label_vi}: không an toàn khi {g.band_vi}; {g.rule_vi}. {g.why_vi}
          </List.Item>
        ))}
      </List>
    </>,
    <>
      <b>Bản tin {String(doc.decision_hour).padStart(2, '0')}:00 mỗi tối</b>: mô hình báo trước cả ngày cho 8 ô{' '}
      {doc.slot_hours} giờ của ngày mai (tầm +3 … +24 giờ). Ô "an toàn" khi khả năng không an toàn dưới ngưỡng của nhóm ở
      tầm đó. Các ô an toàn liền nhau ghép thành khung giờ. {doc.safe_meaning_vi}
    </>,
    <>
      <b>Báo "an toàn" thì đúng</b> (độ tin cậy của khung an toàn) = trong các ô báo an toàn, bao nhiêu % thật sự an
      toàn. <b>Giờ an toàn tìm ra</b> = trong các ô thật sự an toàn, bao nhiêu % được báo an toàn.{' '}
      <b>Giờ xấu báo trước</b> = trong các ô không an toàn, bao nhiêu % được báo trước. Ngưỡng chọn trên validation
      (01–06/2016), tập kiểm tra {dayText(doc.test_period.first_day)} – {dayText(doc.test_period.last_day)} chấm một lần
      ({count(w.n_slots)} ô {doc.slot_hours} giờ có đủ mọi cách cho {group.label_vi.toLowerCase()}). KTC 95%: bootstrap
      khối {doc.bootstrap.block_days} ngày, {reps} lần lấy mẫu; khoảng chênh chứa 0 thì ghi "chưa chắc khác". Rê chuột
      (hoặc Tab) vào một số để xem khoảng tin cậy.
    </>,
    <>
      Trên tập kiểm tra {pct(truthSafe, 0)} số ô {doc.slot_hours} giờ thật sự an toàn cho {group.label_vi.toLowerCase()}, nên
      đoán "an toàn" cho mọi ô cũng đúng {pct(truthSafe, 0)}. Nhóm càng nhạy cảm thì ngưỡng càng thấp: bắt được nhiều giờ
      xấu hơn, đổi lại báo nhầm nhiều hơn và còn ít giờ an toàn hơn. Trẻ em và người cao tuổi dùng cùng định nghĩa nên
      cùng số; chỉ lời khuyên khác.
    </>,
    <>
      <b>Cách đơn giản để so</b>: {doc.baselines.map((b) => `${b.label_vi} (${b.rule_vi})`).join('; ')}. Mỗi cách có ngưỡng
      riêng chọn trên validation bằng cùng luật của nhóm. Bảng "Theo tầm báo" tính trên mọi giờ gốc của tập kiểm tra,
      không chỉ 21:00.
    </>,
    ...doc.caveats_vi.map((c, i) => <span key={`c${i}`}>{c}</span>),
    <>
      <b>Nguồn lời khuyên</b>:
      <List size="sm" mt={4} spacing={2}>
        {doc.sources.map((s) => (
          <List.Item key={s.key}>
            {s.label}. {s.note}
          </List.Item>
        ))}
      </List>
    </>,
    <>{doc.disclaimer_vi}</>,
  ]
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------
export function AdvicePage() {
  const [params, setParams] = useSearchParams()
  const nhom = params.get('nhom')
  const [groupKey, setGroupKey] = useState<GroupKey>(isGroupKey(nhom) ? nhom : 'children')
  const [station, setStation] = useState(params.get('tram') ?? '4')
  const [date, setDate] = useState<string | null>(params.get('ngay'))
  const [tab, setTab] = useState<string | null>('tomorrow')
  const doc = useAdviceGroups()
  const day = useSafeHours(station, date)

  const update = (next: { nhom?: string; tram?: string; ngay?: string | null }) => {
    const p = new URLSearchParams(params)
    for (const [k, v] of Object.entries(next)) {
      if (v) p.set(k, v)
      else p.delete(k)
    }
    setParams(p, { replace: true })
  }

  const group = doc.data?.groups.find((g) => g.key === groupKey) ?? null
  const shown = day.data ?? day.previous

  return (
    <Stack gap="lg">
      <PageHeader
        title="Lời khuyên sức khỏe"
        description="Ngày mai giờ nào an toàn để ra ngoài, cho từng nhóm người. Từ bản tin 21:00 tối hôm trước."
        actions={doc.data && <ReviewBadge first={doc.data.test_period.first_day} last={doc.data.test_period.last_day} />}
      />
      {doc.error ? (
        <ErrorAlert title="Không đọc được lời khuyên" message={doc.error} />
      ) : !doc.data || !group ? (
        <LoadingBlock height={260} />
      ) : (
        <>
          <Panel busy={day.loading && shown != null}>
            <Group align="flex-end" gap="md" wrap="wrap" mb="lg">
              <SegmentedControl
                value={groupKey}
                onChange={(v) => {
                  if (!isGroupKey(v)) return
                  setGroupKey(v)
                  update({ nhom: v })
                }}
                data={GROUP_KEYS.map((k) => ({ value: k, label: GROUP_SHORT[k] }))}
                aria-label="Nhóm người"
              />
              <Select
                label="Trạm"
                data={doc.data.stations.map((s) => ({ value: String(s.station_key), label: s.station_name }))}
                value={station}
                onChange={(v) => {
                  if (!v) return
                  setStation(v)
                  setDate(null)
                  update({ tram: v, ngay: null })
                }}
                allowDeselect={false}
                searchable
                w={180}
              />
              <DateField
                label="Ngày được báo"
                value={shown?.date ?? ''}
                min={doc.data.test_period.first_day}
                max={doc.data.test_period.last_day}
                onChange={(v) => {
                  setDate(v)
                  update({ ngay: v })
                }}
              />
              {shown?.is_default && (
                <Tooltip label={shown.default_rule_vi} multiline w={320} events={TIP_EVENTS}>
                  <IconInfoCircle
                    size={16}
                    stroke={1.6}
                    color={INK.muted}
                    tabIndex={0}
                    aria-label={`Ngày mặc định: ${shown.default_rule_vi}`}
                    style={{ marginBottom: 10, cursor: 'help' }}
                  />
                </Tooltip>
              )}
            </Group>
            {day.error ? (
              <EmptyState title="Không có bản tin cho ngày này" description={day.error} />
            ) : shown ? (
              <SafeHoursView data={shown} group={group} doc={doc.data} />
            ) : (
              <LoadingBlock height={220} />
            )}
          </Panel>

          <Tabs value={tab} onChange={setTab} keepMounted={false}>
            <Tabs.List>
              <Tabs.Tab value="tomorrow">Độ tin cậy cho {group.label_vi.toLowerCase()}</Tabs.Tab>
              <Tabs.Tab value="groups">So các nhóm</Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="tomorrow" pt="md">
              <Stack gap="md">
                <Kpis doc={doc.data} group={group} />
                <Panel title="Mô hình và các cách đơn giản" description={`Ô ${doc.data.slot_hours} giờ của bản tin ${String(doc.data.decision_hour).padStart(2, '0')}:00, tập kiểm tra.`}>
                  <BaselineTable doc={doc.data} group={group} />
                  <Accordion variant="default" mt="sm" chevronPosition="left">
                    <Accordion.Item value="horizon" style={{ borderBottom: 0 }}>
                      <Accordion.Control px={0}>
                        <Text size="sm" fw={500}>
                          Theo tầm báo
                        </Text>
                      </Accordion.Control>
                      <Accordion.Panel>
                        <HorizonTable group={group} />
                      </Accordion.Panel>
                    </Accordion.Item>
                  </Accordion>
                </Panel>
              </Stack>
            </Tabs.Panel>
            <Tabs.Panel value="groups" pt="md">
              <Panel title="Bốn nhóm, cùng một mô hình" description="Nhóm càng nhạy cảm: báo trước nhiều giờ xấu hơn, đổi lại ít giờ an toàn hơn.">
                <GroupsTable doc={doc.data} />
              </Panel>
            </Tabs.Panel>
          </Tabs>

          <HowToRead items={notes(doc.data, group)} />
        </>
      )}
    </Stack>
  )
}
