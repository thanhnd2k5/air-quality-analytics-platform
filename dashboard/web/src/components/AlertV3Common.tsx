import { Accordion, Group, List, Paper, Text } from '@mantine/core'
import { IconArrowDownRight, IconArrowUpRight, IconEqual, IconInfoCircle } from '@tabler/icons-react'
import type { ReactNode } from 'react'
import { INK, STATUS } from '../theme'
import type { Tone } from './AlertV3Utils'

const TONE = {
  better: { word: 'tốt hơn', color: STATUS.good, Icon: IconArrowUpRight },
  worse: { word: 'kém hơn', color: STATUS.critical, Icon: IconArrowDownRight },
  same: { word: 'ngang', color: INK.muted, Icon: IconEqual },
  // The 95% interval of the gain contains 0: the point estimate alone does not say which is better.
  unsure: { word: 'chưa chắc khác', color: INK.muted, Icon: IconEqual },
} as const

type CompareStatProps = {
  label: string
  /** The number this tile is about (new model / the model). */
  value: string
  unit?: string
  /** What it is compared with ("cũ", "persistence") and its value. */
  baseName: string
  baseValue: string
  /** Signed change, already formatted ("+0,1 điểm"). */
  delta: string
  tone: Tone
  /** Optional 95% interval of the change, already formatted ("KTC 95%: …"). */
  ci?: string
}

/** KPI tile: value, then the reference value and the change in words (colour is never alone). */
export function CompareStat({ label, value, unit, baseName, baseValue, delta, tone, ci }: CompareStatProps) {
  const t = TONE[tone]
  return (
    <Paper withBorder px="lg" py="md">
      <Text size="xs" c="dimmed" fw={500}>
        {label}
      </Text>
      <Group gap={6} align="baseline" mt={6} wrap="nowrap">
        <Text fz={26} fw={650} lh={1.1}>
          {value}
        </Text>
        {unit && (
          <Text size="sm" c="dimmed">
            {unit}
          </Text>
        )}
      </Group>
      <Group gap={6} mt={8} wrap="nowrap">
        <t.Icon size={16} stroke={2} color={t.color} aria-hidden style={{ flex: 'none' }} />
        <Text size="xs" c="dimmed" className="tabular">
          <Text span inherit c={INK.primary} fw={600}>
            {delta}
          </Text>{' '}
          · {t.word} {baseName} ({baseValue})
        </Text>
      </Group>
      {ci && (
        <Text size="xs" c="dimmed" className="tabular" mt={4} pl={22}>
          {ci}
        </Text>
      )}
    </Paper>
  )
}

/** One collapsed "Cách đọc" block: a few short bullets. */
export function HowToRead({ items, footer }: { items: ReactNode[]; footer?: ReactNode }) {
  return (
    <Accordion variant="contained" radius="md" styles={{ item: { background: INK.surface } }}>
      <Accordion.Item value="read">
        <Accordion.Control icon={<IconInfoCircle size={18} stroke={1.6} color={INK.muted} />}>
          <Text size="sm" fw={600}>
            Cách đọc
          </Text>
        </Accordion.Control>
        <Accordion.Panel>
          <List size="sm" spacing={8} c={INK.secondary} maw={860}>
            {items.map((item, i) => (
              <List.Item key={i}>{item}</List.Item>
            ))}
          </List>
          {footer}
        </Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  )
}
