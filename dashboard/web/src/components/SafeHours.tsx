import { Badge, Box, Group, Stack, Text, Tooltip } from '@mantine/core'
import { IconAlertTriangle, IconCheck, IconHistory, IconX } from '@tabler/icons-react'
import type { AdviceGroup, AdviceGroups, AdviceSafeHours } from '../api/advice'
import { fmtNum } from '../format'
import { INK, NEUTRAL_SERIES, STATUS } from '../theme'
import { LEVEL_COLORS } from './AlertV3Levels'
import { pct, TIP_EVENTS } from './AlertV3Utils'
import { Dot } from './Pm25Badge'
import { dayText, issuedText, slotText, windowsText } from './adviceShared'

const SAFE = { label: 'An toàn', color: STATUS.good, Icon: IconCheck }
const UNSAFE = { label: 'Không an toàn', color: STATUS.critical, Icon: IconAlertTriangle }

/** Light tint of a status colour behind dark text (the colour itself stays on the border and icon). */
const tint = (hex: string) => `${hex}1f`

const GRID8 = { display: 'grid', gridTemplateColumns: 'repeat(8, minmax(0, 1fr))', gap: 6 } as const

type Props = {
  data: AdviceSafeHours
  group: AdviceGroup
  doc: AdviceGroups
  /** Show the true outcome under the strip ("Xem lại"); the page is on the test period. */
  review?: boolean
  /** Show the advice line for the worst slot. */
  advice?: boolean
  compact?: boolean
}

/** One sentence: tomorrow's safe windows for the group. */
export function SafeHeadline({ data, group, size = 'md' }: { data: AdviceSafeHours; group: AdviceGroup; size?: 'sm' | 'md' }) {
  const g = data.groups[group.key]
  const who = group.label_vi.toLowerCase()
  const day = dayText(data.date).slice(0, 5)
  return (
    <Text size={size} fw={500}>
      {g.windows.length > 0 ? (
        <>
          Ngày mai ({day}) an toàn cho {who}:{' '}
          <Text span inherit fw={700} className="tabular">
            {windowsText(g.windows)}
          </Text>
        </>
      ) : (
        <>
          Ngày mai ({day}) <b>không có giờ nào an toàn</b> cho {who}.
        </>
      )}
    </Text>
  )
}

/** The 8 slots of tomorrow: time, then "An toàn" / "Không an toàn" with its icon. */
export function SlotStrip({ data, group, hours, compact = false }: { data: AdviceSafeHours; group: AdviceGroup; hours: number; compact?: boolean }) {
  const g = data.groups[group.key]
  return (
    <Box style={GRID8}>
      {data.slots.map((s, i) => {
        const u = g.unsafe[i]
        const st = u == null ? null : u ? UNSAFE : SAFE
        const time = slotText(s.start_hour, hours)
        return (
          <Tooltip
            key={s.h}
            multiline
            w={230}
            events={TIP_EVENTS}
            label={
              st
                ? `${time}: ${st.label}. Khả năng không an toàn ${pct(g.p_unsafe[i], 0)} (tầm +${s.h} giờ).`
                : `${time}: không có dự báo (thiếu số đo lúc ra bản tin).`
            }
          >
            <Box
              tabIndex={0}
              aria-label={`${time}: ${st?.label ?? 'không có dự báo'}`}
              style={{
                borderRadius: 8,
                padding: compact ? '6px 8px' : '8px 10px',
                background: st ? tint(st.color) : INK.page,
                borderTop: `3px solid ${st?.color ?? NEUTRAL_SERIES.soft}`,
              }}
            >
              <Text size="xs" c="dimmed" className="tabular" style={{ whiteSpace: 'nowrap' }}>
                {slotText(s.start_hour, hours)}
              </Text>
              <Group gap={4} wrap="nowrap" mt={2}>
                {st && <st.Icon size={14} stroke={2.2} color={st.color} aria-hidden style={{ flex: 'none' }} />}
                <Text fz={13} fw={600} lh={1.25} c={INK.primary} style={{ whiteSpace: 'nowrap' }}>
                  {st?.label ?? '—'}
                </Text>
              </Group>
            </Box>
          </Tooltip>
        )
      })}
    </Box>
  )
}

/** Tomorrow for one group: the sentence with the safe windows, the 8-slot strip, the advice. */
export function SafeHoursView({ data, group, doc, review = true, advice = true, compact = false }: Props) {
  const g = data.groups[group.key]
  const hours = doc.slot_hours
  const missing = g.unsafe.filter((u) => u == null).length
  const levels = g.advice_level.filter((v): v is number => v != null)
  const worst = levels.length ? Math.max(...levels) : null
  const level = worst != null ? doc.levels[worst] : null

  return (
    <Stack gap={compact ? 'sm' : 'md'}>
      <Box>
        <SafeHeadline data={data} group={group} size={compact ? 'sm' : 'md'} />
        {!compact && (
          <Text size="xs" c="dimmed" mt={2}>
            {data.station_name} · bản tin {issuedText(data.issued_at)}
            {missing > 0 && <> · {missing} ô không có dự báo</>}
          </Text>
        )}
      </Box>

      <SlotStrip data={data} group={group} hours={hours} compact={compact} />

      {review && <Review data={data} group={group} hours={hours} />}

      {advice && level && worst != null && (
        <Box>
          <Group gap={8} wrap="nowrap" align="baseline">
            <Tooltip label={`Mức xấu nhất ngày mai: ${level.name_vi} (${level.range} µg/m³)`} events={TIP_EVENTS}>
              <Badge
                variant="light"
                color="gray"
                tabIndex={0}
                leftSection={<Dot color={LEVEL_COLORS[worst]} size={8} />}
                styles={{ root: { flex: 'none' }, label: { color: INK.primary } }}
              >
                Lúc xấu nhất: {level.name_vi}
              </Badge>
            </Tooltip>
            <Text size="sm">{group.advice_vi[worst]}</Text>
          </Group>
          <Text size="xs" c="dimmed" mt={4}>
            Thông tin chung, không phải lời khuyên y tế.
          </Text>
        </Box>
      )}
    </Stack>
  )
}

/** The true outcome, read after the fact: a thin bar per slot and whether the call held (✓ / ✗). */
function Review({ data, group, hours }: { data: AdviceSafeHours; group: AdviceGroup; hours: number }) {
  const g = data.groups[group.key]
  return (
    <Box>
      <Group gap={6} wrap="nowrap" mb={4}>
        <IconHistory size={14} stroke={1.8} color={INK.muted} aria-hidden />
        <Text size="xs" c="dimmed">
          Xem lại · thực tế an toàn: {g.truth_windows.length ? windowsText(g.truth_windows) : 'không có giờ nào'}
        </Text>
      </Group>
      <Box style={GRID8}>
        {data.slots.map((s, i) => {
          const t = g.truth_unsafe[i]
          const u = g.unsafe[i]
          const st = t == null ? null : t ? UNSAFE : SAFE
          const right = t == null || u == null ? null : t === u
          const verdict = right == null ? null : right ? 'đúng' : u ? 'báo nhầm' : 'bỏ sót'
          const time = slotText(s.start_hour, hours)
          const tip = st
            ? `Thực tế ${time}: ${st.label}${s.obs_max_pm25 != null ? `, cao nhất ${fmtNum(s.obs_max_pm25, 0)} µg/m³` : ''}. Dự báo ${verdict ?? 'không có'}.`
            : `Thực tế ${time}: thiếu số đo.`
          return (
            <Tooltip key={s.h} label={tip} multiline w={230} events={TIP_EVENTS}>
              <Group gap={4} wrap="nowrap" tabIndex={0} aria-label={tip}>
                <Box
                  h={4}
                  style={{
                    flex: 1,
                    borderRadius: 2,
                    background: st?.color ?? 'transparent',
                    border: st ? 'none' : `1px dashed ${NEUTRAL_SERIES.soft}`,
                  }}
                />
                {right == null ? (
                  <Text size="xs" c="dimmed" w={14} ta="center">
                    –
                  </Text>
                ) : right ? (
                  <IconCheck size={14} stroke={2.2} color={INK.muted} aria-hidden style={{ flex: 'none' }} />
                ) : (
                  <IconX size={14} stroke={2.4} color={STATUS.critical} aria-hidden style={{ flex: 'none' }} />
                )}
              </Group>
            </Tooltip>
          )
        })}
      </Box>
    </Box>
  )
}

/** "Xem lại" badge for headers: the page replays the test period, it is not a live forecast. */
export function ReviewBadge({ first, last }: { first: string; last: string }) {
  return (
    <Badge color="gray" variant="light" leftSection={<IconHistory size={12} />}>
      Xem lại tập kiểm tra {dayText(first)} – {dayText(last)}
    </Badge>
  )
}
