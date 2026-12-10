import { Group, Table, Text } from '@mantine/core'
import type { LevelScores } from '../api/alerts'
import { count, pct } from './AlertV3Utils'
import { LEVEL_COLORS, LEVEL_NAMES, LEVEL_RANGES } from './AlertV3Levels'
import { Dot } from './Pm25Badge'

/** A level name with its colour dot: colour is never the only cue. */
export function LevelLabel({ level, size = 'sm' }: { level: number | null | undefined; size?: 'xs' | 'sm' }) {
  if (level == null || level < 0 || level > 3)
    return (
      <Text span size={size}>
        —
      </Text>
    )
  return (
    <Group gap={6} wrap="nowrap" component="span" style={{ display: 'inline-flex' }}>
      <Dot color={LEVEL_COLORS[level]} />
      <Text span size={size} fw={600}>
        {LEVEL_NAMES[level]}
      </Text>
    </Group>
  )
}

// One hue, light → dark, by the share of the row (sequential: more = darker).
const shade = (share: number) =>
  `color-mix(in srgb, var(--mantine-color-brand-5) ${Math.round(Math.min(1, share) * 45)}%, white)`

/**
 * 4×4 confusion matrix: rows = actual level at t + h, columns = level the model forecast.
 * Each cell: count and its share of the row; the diagonal (right level) is bold. Last column: F1.
 */
export function AlertV3LevelMatrix({ levels }: { levels: LevelScores }) {
  const rowTotals = levels.confusion.map((r) => r.reduce((a, b) => a + b, 0))
  return (
    <Table.ScrollContainer minWidth={400}>
      <Table withTableBorder withColumnBorders fz="xs" verticalSpacing={6} horizontalSpacing={8}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Thực tế ↓ · Báo →</Table.Th>
            {LEVEL_NAMES.map((_, j) => (
              <Table.Th key={j} style={{ textAlign: 'center' }}>
                <LevelLabel level={j} size="xs" />
              </Table.Th>
            ))}
            <Table.Th ta="right">F1</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {levels.confusion.map((row, i) => (
            <Table.Tr key={i}>
              <Table.Th>
                <LevelLabel level={i} size="xs" />
                <Text size="xs" c="dimmed">
                  {LEVEL_RANGES[i]}
                </Text>
              </Table.Th>
              {row.map((v, j) => {
                const share = rowTotals[i] ? v / rowTotals[i] : 0
                return (
                  <Table.Td key={j} style={{ background: shade(share), textAlign: 'center' }}>
                    <Text size="sm" fw={i === j ? 700 : 400} className="tabular">
                      {count(v)}
                    </Text>
                    <Text size="xs" c={i === j ? undefined : 'dimmed'} fw={i === j ? 600 : 400} className="tabular">
                      {pct(share, 0)}
                    </Text>
                  </Table.Td>
                )
              })}
              <Table.Td ta="right" className="tabular">
                {pct(levels.f1_per_level[i])}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}
