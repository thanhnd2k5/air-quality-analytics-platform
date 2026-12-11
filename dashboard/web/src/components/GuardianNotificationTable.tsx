// Người gác dữ liệu on /may-do-hong: every notification 2013-2016, filterable by level.
import { Group, Paper, SegmentedControl, Table, Text, Title } from '@mantine/core'
import { useEffect, useState } from 'react'
import { fetchGuardianNotifications, SEVERITIES, type GuardianNotificationList, type Severity } from '../api/guardian'
import { NotificationText, SeverityBadge } from './Guardian'
import { hourShort, pct } from './guardianShared'
import { EmptyState, LoadingBlock } from './States'

const LIMIT = 200

export function GuardianNotificationTable() {
  const [level, setLevel] = useState<Severity | 'all'>('Nghiêm trọng')
  const [res, setRes] = useState<{ key: string; data: GuardianNotificationList | null } | null>(null)

  useEffect(() => {
    let alive = true
    fetchGuardianNotifications({ severity: level === 'all' ? null : level, exact: true, limit: LIMIT })
      .then((data) => {
        if (alive) setRes({ key: level, data })
      })
      .catch(() => {
        if (alive) setRes({ key: level, data: null })
      })
    return () => {
      alive = false
    }
  }, [level])

  const data = res?.key === level ? res.data : undefined
  const counts = data?.counts
  const all = counts ? SEVERITIES.reduce((s, k) => s + counts[k], 0) : null
  const label = (name: string, v: number | null | undefined) => (v == null ? name : `${name} (${v.toLocaleString('vi-VN')})`)

  return (
    <Paper withBorder p="md">
      <Group justify="space-between" mb="sm" wrap="wrap">
        <Title order={3} size="h4">
          Thông báo của người gác
        </Title>
        <SegmentedControl
          size="xs"
          value={level}
          onChange={(v) => setLevel(v as Severity | 'all')}
          data={[
            ...SEVERITIES.map((s) => ({ value: s, label: label(s, counts?.[s]) })),
            { value: 'all', label: label('Tất cả', all) },
          ]}
          aria-label="Lọc theo mức"
        />
      </Group>
      {data === undefined ? (
        <LoadingBlock height={200} />
      ) : data === null ? (
        <EmptyState title="Không đọc được thông báo" description="/api/quality/guardian/notifications" />
      ) : (
        <>
          <Table.ScrollContainer minWidth={900} mah={480}>
            <Table striped highlightOnHover stickyHeader verticalSpacing={6} fz="sm">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Giờ</Table.Th>
                  <Table.Th>Trạm</Table.Th>
                  <Table.Th>Lý do</Table.Th>
                  <Table.Th>Số đo → dùng</Table.Th>
                  <Table.Th>Cảnh báo giờ tới</Table.Th>
                  <Table.Th>Mức</Table.Th>
                  <Table.Th>Việc nên làm</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.notifications.map((n) => (
                  <Table.Tr key={n.notification_id}>
                    <Table.Td style={{ whiteSpace: 'nowrap' }}>
                      {hourShort(n.issued_at)}/{n.issued_at.slice(0, 4)}
                    </Table.Td>
                    <Table.Td>{n.station_name}</Table.Td>
                    <Table.Td>{n.detectors_vi}</Table.Td>
                    <Table.Td style={{ whiteSpace: 'nowrap' }}>
                      <NotificationText n={n} />
                    </Table.Td>
                    <Table.Td style={{ whiteSpace: 'nowrap' }}>
                      {n.p_raw == null ? '—' : `${pct(n.p_raw)} → ${pct(n.p_sub)}`}
                    </Table.Td>
                    <Table.Td style={{ whiteSpace: 'nowrap' }}>
                      <SeverityBadge s={n.severity} />
                      {n.kind === 'escalation' && (
                        <Text size="xs" c="dimmed">
                          nâng mức
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>{n.action}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          {data.total > data.returned && (
            <Text size="xs" c="dimmed" mt="xs">
              Hiện {data.returned} thông báo mới nhất trên {data.total.toLocaleString('vi-VN')}.
            </Text>
          )}
        </>
      )}
    </Paper>
  )
}
