import { Group, Paper, SimpleGrid, Stack, Text } from '@mantine/core'
import { INK } from '../theme'
import { changeWords, levels, polLabel, signedPct, UNIT, type ScopeFigures } from './PolicyShared'

type TileProps = { label: string; value: string; unit?: string; sub?: string }

/** KPI tile: label, one number, one short line. No paragraphs. */
function Tile({ label, value, unit, sub }: TileProps) {
  return (
    <Paper withBorder px="lg" py="md">
      <Text size="xs" c="dimmed" fw={500}>
        {label}
      </Text>
      <Group gap={6} align="baseline" mt={6} wrap="nowrap">
        <Text fz={24} fw={650} lh={1.1} style={{ whiteSpace: 'nowrap' }}>
          {value}
        </Text>
        {unit && (
          <Text size="sm" c="dimmed">
            {unit}
          </Text>
        )}
      </Group>
      {sub && (
        <Text size="xs" c="dimmed" mt={6}>
          {sub}
        </Text>
      )}
    </Paper>
  )
}

type Props = {
  pollutant: string
  figures: ScopeFigures
  /** Station name; null for the whole city. */
  station: string | null
  first: number
  last: number
}

/** The one sentence the page answers, then four tiles for the same pollutant and scope. */
export function PolicySummary({ pollutant, figures, station, first, last }: Props) {
  const pol = polLabel(pollutant)
  const paper = figures.paperPct
  return (
    <Stack gap="md">
      <Text fz={17} lh={1.5} c={INK.primary}>
        {station ? `Tại trạm ${station}, ${pol}` : pol}{' '}
        <Text span inherit fw={700}>
          {changeWords(figures.pct)}
        </Text>{' '}
        từ {first} đến {last} sau khi trừ ảnh hưởng thời tiết (số đo thô: {signedPct(figures.obsPct)}
        {paper != null && `; bài báo Vu et al. 2019${station ? ', toàn Bắc Kinh' : ''}: ${signedPct(paper, 0)}`}).
      </Text>
      <SimpleGrid cols={{ base: 2, md: 4 }} spacing="md">
        <Tile label="Thay đổi đã trừ thời tiết" value={signedPct(figures.pct)} sub={`${first} → ${last}`} />
        <Tile label="Số đo thô" value={signedPct(figures.obsPct)} sub="chưa trừ thời tiết" />
        <Tile
          label={`Mức trung bình ${first} → ${last}`}
          value={levels(figures.normFrom, figures.normTo, pollutant)}
          unit={UNIT}
          sub={`đã trừ thời tiết · số đo ${levels(figures.obsFrom, figures.obsTo, pollutant)}`}
        />
        <Tile
          label="Bài báo Vu et al. 2019"
          value={paper == null ? '—' : signedPct(paper, 0)}
          sub="toàn Bắc Kinh, đã trừ thời tiết"
        />
      </SimpleGrid>
    </Stack>
  )
}
