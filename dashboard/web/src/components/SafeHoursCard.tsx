import { Anchor, Box, Group, Paper, SegmentedControl, Stack, Text } from '@mantine/core'
import { IconArrowRight } from '@tabler/icons-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { GROUP_KEYS, type GroupKey } from '../api/advice'
import { SafeHeadline, SlotStrip } from './SafeHours'
import { GROUP_SHORT, isGroupKey, nextDay, useAdviceGroups, useSafeHours } from './adviceShared'
import { LoadingBlock } from './States'

type Props = {
  station: string | number
  /** Any hour of the day the bulletin is read on (ISO); tomorrow = the next calendar day. */
  origin: string | null
}

/** "Khung giờ an toàn ngày mai" for /bao-truoc: one sentence and the 8 slots; the rest is on /loi-khuyen. */
export function SafeHoursCard({ station, origin }: Props) {
  const [groupKey, setGroupKey] = useState<GroupKey>('children')
  const date = origin ? nextDay(origin) : null
  const doc = useAdviceGroups()
  const day = useSafeHours(station, date)
  const group = doc.data?.groups.find((g) => g.key === groupKey) ?? null
  const shown = day.data ?? day.previous
  const link = `/loi-khuyen?nhom=${groupKey}&tram=${station}${date ? `&ngay=${date}` : ''}`

  return (
    <Paper withBorder px="lg" py="md" component="section" aria-label="Khung giờ an toàn ngày mai">
      <Group justify="space-between" gap="sm" wrap="wrap" mb="sm">
        <Text size="sm" fw={600}>
          Khung giờ an toàn ngày mai
        </Text>
        <Group gap="md" wrap="wrap">
          <SegmentedControl
            size="xs"
            value={groupKey}
            onChange={(v) => isGroupKey(v) && setGroupKey(v)}
            data={GROUP_KEYS.map((k) => ({ value: k, label: GROUP_SHORT[k] }))}
            aria-label="Nhóm người"
          />
          <Anchor component={Link} to={link} size="sm">
            <Group gap={4} wrap="nowrap">
              Xem đầy đủ
              <IconArrowRight size={14} />
            </Group>
          </Anchor>
        </Group>
      </Group>
      {doc.error ? (
        <Text size="sm" c="dimmed">
          Không đọc được lời khuyên: {doc.error}
        </Text>
      ) : day.error ? (
        <Text size="sm" c="dimmed">
          Không có bản tin 21:00 cho ngày này (ngoài tập kiểm tra hoặc thiếu dự báo).
        </Text>
      ) : shown && group && doc.data ? (
        <Box aria-busy={day.loading || undefined} style={{ opacity: day.loading ? 0.55 : 1, transition: 'opacity 150ms ease-out' }}>
          <Stack gap="sm">
            <SafeHeadline data={shown} group={group} size="sm" />
            <SlotStrip data={shown} group={group} hours={doc.data.slot_hours} compact />
          </Stack>
        </Box>
      ) : (
        <LoadingBlock height={90} />
      )}
    </Paper>
  )
}
