import { Box, Text, Tooltip, UnstyledButton } from '@mantine/core'
import type { AlertV3Next24, Next24Cell } from '../api/alerts'
import { fmtNum } from '../format'
import { INK, NEUTRAL_SERIES } from '../theme'
import { pct } from './AlertV3Utils'
import { LEVEL_COLORS, LEVEL_NAMES } from './AlertV3Levels'

// Text on the level fill: dark on the light fills (Vàng, Cam), white on the dark ones.
const ON_LEVEL = ['#ffffff', INK.primary, INK.primary, '#ffffff']

function hourOf(iso: string | null | undefined) {
  return iso ? `${iso.slice(11, 13)}:00` : ''
}

function dayOf(iso: string | null | undefined) {
  return iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : ''
}

function cellTip(c: Next24Cell) {
  if (!c.available || c.pred_level == null) return 'Không có dự báo cho tầm này (ngoài tập kiểm tra hoặc thiếu số đo).'
  const p = c.p_level?.[c.pred_level]
  const actual =
    c.y_level_vi != null ? `Thực tế: ${c.y_level_vi} (${fmtNum(c.pm25_target, 0)} µg/m³).` : 'Chưa có số đo thực tế.'
  return `${hourOf(c.target_time)} ${dayOf(c.target_time)} · báo ${c.pred_level_vi}${p != null ? ` (khả năng ${pct(p, 0)})` : ''}. ${actual} ${
    c.has_explanation ? 'Bấm để xem vì sao.' : 'Giờ này không có giải thích tính sẵn.'
  }`
}

type Props = {
  data: AlertV3Next24
  selected: number | null
  onPick: (horizon: number) => void
}

/**
 * The next 24 hours for one station: one coloured cell per horizon (+3 … +24) with the level
 * name, and a thin row of the actual levels underneath. Colour is never alone: every cell
 * carries its level name, and the actual row has its own label.
 */
export function AlertV3Next24Strip({ data, selected, onPick }: Props) {
  return (
    <Box>
      <Box style={{ display: 'grid', gridTemplateColumns: '64px repeat(8, minmax(0, 1fr))', gap: 6, alignItems: 'stretch' }}>
        <Text size="xs" c="dimmed" style={{ alignSelf: 'center' }}>
          Dự báo
        </Text>
        {data.cells.map((c) => {
          const lv = c.available ? c.pred_level : null
          const fill = lv != null ? LEVEL_COLORS[lv] : INK.grid
          const ink = lv != null ? ON_LEVEL[lv] : INK.muted
          const isSel = selected === c.horizon_h
          return (
            <Tooltip key={c.horizon_h} label={cellTip(c)} multiline w={260} withArrow openDelay={150}>
              <UnstyledButton
                onClick={() => lv != null && onPick(c.horizon_h)}
                disabled={lv == null}
                aria-pressed={isSel}
                aria-label={`+${c.horizon_h} giờ: ${lv != null ? LEVEL_NAMES[lv] : 'không có dự báo'}`}
                style={{
                  background: fill,
                  color: ink,
                  borderRadius: 8,
                  padding: '10px 8px',
                  minHeight: 84,
                  outline: isSel ? `3px solid ${INK.primary}` : 'none',
                  outlineOffset: 2,
                  cursor: lv != null ? 'pointer' : 'default',
                }}
              >
                <Text size="xs" fw={500} c="inherit" style={{ opacity: 0.9 }}>
                  +{c.horizon_h} giờ
                </Text>
                <Text fz={18} fw={700} c="inherit" lh={1.2} mt={2}>
                  {lv != null ? LEVEL_NAMES[lv] : '—'}
                </Text>
                <Text size="xs" c="inherit" className="tabular" style={{ opacity: 0.9 }}>
                  {hourOf(c.target_time)} {dayOf(c.target_time)}
                </Text>
              </UnstyledButton>
            </Tooltip>
          )
        })}
        <Text size="xs" c="dimmed" style={{ alignSelf: 'center' }}>
          Thực tế
        </Text>
        {data.cells.map((c) => {
          const y = c.y_level
          return (
              <Box
                key={c.horizon_h}
                style={{
                  height: 10,
                  borderRadius: 4,
                  background: y != null ? LEVEL_COLORS[y] : 'transparent',
                  border: y != null ? 'none' : `1px dashed ${NEUTRAL_SERIES.soft}`,
                }}
                aria-label={`Thực tế +${c.horizon_h} giờ: ${y != null ? LEVEL_NAMES[y] : 'không có số đo'}`}
              />
          )
        })}
        <span />
        {data.cells.map((c) => (
          <Text key={c.horizon_h} size="xs" c={c.y_level != null ? INK.secondary : 'dimmed'} ta="center">
            {c.y_level != null ? LEVEL_NAMES[c.y_level] : '—'}
          </Text>
        ))}
      </Box>
    </Box>
  )
}
