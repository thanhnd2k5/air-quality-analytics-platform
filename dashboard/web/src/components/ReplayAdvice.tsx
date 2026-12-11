import { Anchor, Badge, Group, Paper, Select, Text, Tooltip } from '@mantine/core'
import { IconAlertTriangle, IconCheck } from '@tabler/icons-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { GROUP_KEYS, type GroupKey } from '../api/advice'
import { INK, STATUS } from '../theme'
import { TIP_EVENTS } from './AlertV3Utils'
import { GROUP_SHORT, isGroupKey, issuedText, slotText, useAdviceGroups, useSafeHours } from './adviceShared'

/**
 * One line for the replay: the advice for the replay hour, for the chosen group, from the
 * 21:00 bulletin of the evening before (the slot of tomorrow's strip that holds this hour).
 */
export function ReplayAdvice({ station, hour }: { station: string; hour: string }) {
  const [groupKey, setGroupKey] = useState<GroupKey>('children')
  const doc = useAdviceGroups()
  const day = useSafeHours(station, hour.slice(0, 10))
  const group = doc.data?.groups.find((g) => g.key === groupKey) ?? null
  const slotHours = doc.data?.slot_hours ?? 3
  const i = Math.floor(Number(hour.slice(11, 13)) / slotHours)
  const data = day.data
  const slot = data?.slots[i]
  const g = data?.groups[groupKey]
  const unsafe = g?.unsafe[i]
  const lv = g?.advice_level[i]

  let body
  if (day.loading || !doc.data) body = <Text size="sm" c="dimmed">Đang đọc…</Text>
  else if (!data || !slot || !group || !g) body = <Text size="sm" c="dimmed">Không có bản tin 21:00 cho giờ này.</Text>
  else if (unsafe == null || lv == null) body = <Text size="sm" c="dimmed">Bản tin không có dự báo cho giờ này.</Text>
  else {
    const st = unsafe
      ? { label: 'Không an toàn', color: STATUS.critical, Icon: IconAlertTriangle }
      : { label: 'An toàn', color: STATUS.good, Icon: IconCheck }
    const advice = group.advice_vi[lv]
    body = (
      <Group gap={8} wrap="nowrap" style={{ flex: 1, minWidth: 0 }}>
        <Badge
          variant="light"
          color="gray"
          leftSection={<st.Icon size={12} color={st.color} />}
          styles={{ root: { flex: 'none' }, label: { color: INK.primary } }}
        >
          {st.label}
        </Badge>
        <Tooltip
          label={`Bản tin ${issuedText(data.issued_at)}, ô ${slotText(slot.start_hour, slotHours)}: ${advice} Thông tin chung, không phải lời khuyên y tế.`}
          multiline
          w={340}
          events={TIP_EVENTS}
        >
          <Text size="sm" truncate="end" tabIndex={0} style={{ minWidth: 0 }}>
            {advice}
          </Text>
        </Tooltip>
      </Group>
    )
  }

  return (
    <Paper withBorder px="md" py={8}>
      <Group gap="sm" wrap="nowrap" align="center">
        <Text size="xs" c="dimmed" style={{ flex: 'none' }}>
          Lời khuyên cho
        </Text>
        <Select
          size="xs"
          w={150}
          data={GROUP_KEYS.map((k) => ({ value: k, label: GROUP_SHORT[k] }))}
          value={groupKey}
          onChange={(v) => isGroupKey(v) && setGroupKey(v)}
          allowDeselect={false}
          aria-label="Lời khuyên cho nhóm"
          style={{ flex: 'none' }}
        />
        {body}
        <Anchor
          component={Link}
          size="xs"
          c="dimmed"
          style={{ flex: 'none' }}
          to={`/loi-khuyen?nhom=${groupKey}&tram=${data?.station_key ?? encodeURIComponent(station)}&ngay=${hour.slice(0, 10)}`}
        >
          Chi tiết
        </Anchor>
      </Group>
    </Paper>
  )
}
