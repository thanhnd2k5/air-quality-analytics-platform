import { Box, Group, Table, Text } from '@mantine/core'
import type { AlertV3Side, AlertV3Summary } from '../api/alerts'
import { INK, NEUTRAL_SERIES, SERIES } from '../theme'
import { count, pct } from './AlertV3Utils'

/** Fixed colour per approach (emphasis: the new model in the accent, the references in grey). */
const APPROACH = {
  persistence: { label: 'Persistence', color: NEUTRAL_SERIES.soft },
  old: { label: 'Mô hình cũ', color: NEUTRAL_SERIES.strong },
  flip: { label: 'Đổi trạng thái', color: SERIES.blue },
} as const

type Key = keyof typeof APPROACH

type Row = {
  label: string
  hint: string
  value: (s: AlertV3Side) => number | null
  text: (v: number | null) => string
  higherIsBetter: boolean
  /** Bar length: a share is drawn on 0–100%, a count against the largest of the row. */
  share: boolean
}

function Bar({ fill, color }: { fill: number; color: string }) {
  return (
    <Box h={6} mt={6} style={{ borderRadius: 3, background: INK.grid }} aria-hidden>
      <Box h={6} w={`${Math.max(0, Math.min(1, fill)) * 100}%`} style={{ borderRadius: 3, background: color }} />
    </Box>
  )
}

/**
 * Switch hours (the next hour sits on the other side of the threshold), split up / down, and
 * false alarms, for persistence, the locked model and the state-switch model. One row per measure.
 */
export function AlertV3SwitchTable({ old, flip }: { old: AlertV3Summary; flip: AlertV3Summary }) {
  const thr = count(flip.alert_threshold)
  const sides: Record<Key, AlertV3Side> = { persistence: flip.persistence, old: old.model, flip: flip.model }
  const keys = Object.keys(APPROACH) as Key[]
  const rows: Row[] = [
    {
      label: 'Lên',
      hint: `sạch → ≥ ${thr} · ${count(flip.model.switch.up.n)} giờ`,
      value: (s) => s.switch.up.accuracy,
      text: (v) => pct(v),
      higherIsBetter: true,
      share: true,
    },
    {
      label: 'Xuống',
      hint: `≥ ${thr} → sạch · ${count(flip.model.switch.down.n)} giờ`,
      value: (s) => s.switch.down.accuracy,
      text: (v) => pct(v),
      higherIsBetter: true,
      share: true,
    },
    {
      label: 'Báo nhầm',
      hint: `số giờ báo mà thực tế < ${thr}`,
      value: (s) => s.binary.fp,
      text: (v) => `${count(v)} giờ`,
      higherIsBetter: false,
      share: false,
    },
  ]

  return (
    <Table.ScrollContainer minWidth={560}>
      <Table verticalSpacing={14} horizontalSpacing="lg" withRowBorders>
        <Table.Thead>
          <Table.Tr>
            <Table.Th w="28%">Giờ đổi trạng thái</Table.Th>
            {keys.map((k) => (
              <Table.Th key={k}>
                <Group gap={6} wrap="nowrap">
                  <Box w={10} h={10} style={{ borderRadius: 2, background: APPROACH[k].color, flex: 'none' }} aria-hidden />
                  {APPROACH[k].label}
                </Group>
              </Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map((row) => {
            const values = keys.map((k) => row.value(sides[k]))
            const known = values.filter((v): v is number => v != null)
            const best = known.length ? (row.higherIsBetter ? Math.max(...known) : Math.min(...known)) : null
            const max = known.length ? Math.max(...known) : 0
            return (
              <Table.Tr key={row.label}>
                <Table.Td>
                  <Text size="sm" fw={600}>
                    {row.label}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {row.hint}
                  </Text>
                </Table.Td>
                {keys.map((k, i) => {
                  const v = values[i]
                  return (
                    <Table.Td key={k}>
                      <Text size="sm" fw={v != null && v === best ? 700 : 400} className="tabular">
                        {row.text(v)}
                      </Text>
                      <Bar fill={v == null ? 0 : row.share ? v : max ? v / max : 0} color={APPROACH[k].color} />
                    </Table.Td>
                  )
                })}
              </Table.Tr>
            )
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}
