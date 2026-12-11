import { pm25Level } from '../theme'

/** Xanh < 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115 µg/m³ (index = level code). */
export const LEVEL_NAMES = ['Xanh', 'Vàng', 'Cam', 'Đỏ'] as const
export const LEVEL_RANGES = ['< 35', '35–75', '75–115', '≥ 115'] as const
// The dashboard's PM2.5 band colours (validated as adjacent pairs in theme.ts), one per level.
export const LEVEL_COLORS = [pm25Level(0).color, pm25Level(50).color, pm25Level(100).color, pm25Level(120).color]
/** Lower edge of each level, µg/m³ (the same cut points as LEVEL_RANGES). */
export const LEVEL_EDGES = [0, 35, 75, 115] as const
