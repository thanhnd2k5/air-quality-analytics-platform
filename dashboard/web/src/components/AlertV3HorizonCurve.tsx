import { Table, Text } from '@mantine/core'
import { useMemo } from 'react'
import type { AlertV3HorizonCurve as Curve, HorizonCurveLine, HorizonCurvePoint } from '../api/alerts'
import { fmtNum, fmtSigned } from '../format'
import { INK, NEUTRAL_SERIES, SERIES } from '../theme'
import { pct } from './AlertV3Utils'
import { Chart } from './Chart'

function cutText(p: HorizonCurvePoint) {
  if (p.best_baseline_cut == null) return ''
  return p.best_baseline === 'climatology'
    ? `tỉ lệ Đỏ ≥ ${fmtNum(p.best_baseline_cut, 2)}`
    : `PM2.5(t) ≥ ${fmtNum(p.best_baseline_cut, 0)}`
}

/** Share 0–1 → percentage points, for the gap axis. */
function pp(v: number | null | undefined) {
  return v == null ? null : v * 100
}

/** The strip's line in blue, the other real line in violet, the assumed line grey and dashed. */
function colorOf(line: HorizonCurveLine) {
  if (line.assumed) return NEUTRAL_SERIES.soft
  return line.product ? SERIES.blue : SERIES.violet
}

function pointsOf(curve: Curve, mode: string) {
  return curve.points.filter((p) => p.mode === mode)
}

/** Real lines first (the strip's line on top), then the assumed one. */
function orderedLines(curve: Curve) {
  return [...curve.lines].sort((a, b) => Number(a.assumed) - Number(b.assumed) || Number(b.product) - Number(a.product))
}

/**
 * F1 gap between the model and the strongest simple baseline (chosen on validation) by horizon,
 * one line per input mode: (A) without and with the sentinels outside Beijing, each with its 95%
 * band, and the perfect-prog line dashed and named "giả định". The vertical marker sits where the
 * band of the strip's line first reaches 0.
 */
export function AlertV3HorizonCurve({ curve, height = 360 }: { curve: Curve; height?: number }) {
  const option = useMemo(() => {
    const horizons = curve.horizons
    const lines = orderedLines(curve)
    const at = (mode: string, h: number) => pointsOf(curve, mode).find((p) => p.horizon_h === h)
    const endIdx = curve.gap_end_horizon == null ? -1 : horizons.indexOf(curve.gap_end_horizon)
    const tooltipFor = (params: { dataIndex: number }[]) => {
      const h = horizons[params[0]?.dataIndex ?? -1]
      const first = lines.map((l) => at(l.mode, h)).find(Boolean)
      if (!first) return ''
      const rows = lines.map((l) => {
        const p = at(l.mode, h)
        if (!p) return ''
        const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:4px;background:${colorOf(l)};margin-right:6px"></span>`
        const ci = l.assumed ? '' : ` (KTC 95%: ${fmtSigned(pp(p.gap_ci_lo))} … ${fmtSigned(pp(p.gap_ci_hi))})`
        return `${dot}${l.label_vi}: F1 <b>${pct(p.model_test_f1)}</b>, chênh <b>${fmtSigned(pp(p.gap))} điểm</b>${ci}`
      })
      return [
        `<b>Báo trước ${h} giờ</b>`,
        `Mốc mạnh nhất: ${first.best_baseline_label_vi}: F1 ${pct(first.best_baseline_test_f1)}`,
        ...rows,
      ]
        .filter(Boolean)
        .join('<br/>')
    }

    const series: Record<string, unknown>[] = []
    for (const line of lines) {
      const color = colorOf(line)
      const gap = horizons.map((h) => pp(at(line.mode, h)?.gap))
      if (!line.assumed) {
        // 95% band of the real gap: invisible lower edge + stacked width (no legend entry).
        const stack = `ci-${line.mode}`
        series.push(
          {
            name: `${stack}-lo`,
            type: 'line',
            stack,
            stackStrategy: 'all',
            data: horizons.map((h) => pp(at(line.mode, h)?.gap_ci_lo)),
            symbol: 'none',
            lineStyle: { opacity: 0 },
            silent: true,
            tooltip: { show: false },
          },
          {
            name: `${stack}-width`,
            type: 'line',
            stack,
            stackStrategy: 'all',
            data: horizons.map((h) => {
              const p = at(line.mode, h)
              return p?.gap_ci_lo != null && p.gap_ci_hi != null ? (p.gap_ci_hi - p.gap_ci_lo) * 100 : null
            }),
            symbol: 'none',
            lineStyle: { opacity: 0 },
            areaStyle: { color, opacity: line.product ? 0.12 : 0.08 },
            silent: true,
            tooltip: { show: false },
          },
        )
      }
      series.push({
        name: line.label_vi,
        type: 'line',
        color,
        symbol: line.assumed ? 'emptyCircle' : line.product ? 'circle' : 'diamond',
        symbolSize: line.assumed ? 7 : 8,
        lineStyle: line.assumed ? { type: 'dashed', width: 2 } : { width: 2 },
        z: line.assumed ? 3 : line.product ? 5 : 4,
        data: gap,
        ...(line.product
          ? {
              markLine: {
                symbol: 'none',
                silent: true,
                data: [
                  {
                    yAxis: 0,
                    label: { formatter: '0 = bằng mốc', position: 'end', color: INK.muted, fontSize: 11 },
                    lineStyle: { color: INK.secondary, type: 'solid', width: 1 },
                  },
                  ...(endIdx >= 0
                    ? [
                        {
                          xAxis: endIdx,
                          label: {
                            formatter: curve.gap_end_sentence_vi,
                            position: 'end',
                            align: 'right',
                            distance: 6,
                            color: INK.primary,
                            fontSize: 12,
                            fontWeight: 600,
                          },
                          lineStyle: { color: INK.primary, type: 'solid', width: 1 },
                        },
                      ]
                    : []),
                ],
              },
            }
          : {}),
      })
    }

    return {
      tooltip: { trigger: 'axis', formatter: tooltipFor },
      legend: {
        data: lines.map((l) => ({ name: l.label_vi, itemStyle: { color: colorOf(l) } })),
        left: 0,
      },
      grid: { left: 48, right: 96, top: 72, bottom: 28 },
      xAxis: { type: 'category', data: horizons.map((h) => `${h} giờ`), boundaryGap: false },
      yAxis: { type: 'value', name: 'Chênh F1 (điểm %)' },
      series,
    }
  }, [curve])

  const label = orderedLines(curve)
    .map(
      (l) =>
        `${l.label_vi}: ${pointsOf(curve, l.mode)
          .map((c) => `${c.horizon_h} giờ ${fmtSigned(pp(c.gap))} điểm`)
          .join(', ')}`,
    )
    .join('. ')
  return (
    <Chart
      option={option}
      height={height}
      label={`Chênh F1 giữa mô hình và mốc mạnh nhất theo tầm báo. ${label}. Từ ${curve.gap_end_horizon ?? '—'} giờ khoảng tin cậy của đường dải 24 giờ đang dùng chạm 0: ${curve.gap_end_sentence_vi}.`}
    />
  )
}

/** The same numbers as a table (kept collapsed under the chart). */
export function HorizonCurveTable({ curve }: { curve: Curve }) {
  const lines = orderedLines(curve)
  const real = lines.filter((l) => !l.assumed)
  const assumed = lines.find((l) => l.assumed)
  const first = real[0]
  if (!first) return null
  return (
    <Table.ScrollContainer minWidth={760}>
      <Table fz="xs" verticalSpacing={6} highlightOnHover>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Tầm</Table.Th>
            <Table.Th>Mốc mạnh nhất</Table.Th>
            <Table.Th ta="right">F1 mốc</Table.Th>
            {real.map((l) => (
              <Table.Th key={l.mode} ta="right">
                {l.label_vi}: F1, chênh (KTC 95%)
              </Table.Th>
            ))}
            {assumed && <Table.Th ta="right">F1 giả định</Table.Th>}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {pointsOf(curve, first.mode).map((c) => {
            const a = assumed && pointsOf(curve, assumed.mode).find((p) => p.horizon_h === c.horizon_h)
            return (
              <Table.Tr key={c.horizon_h}>
                <Table.Td>{c.horizon_h} giờ</Table.Td>
                <Table.Td>
                  {c.best_baseline_label_vi}
                  <Text span size="xs" c="dimmed">
                    {' '}
                    ({cutText(c)})
                  </Text>
                </Table.Td>
                <Table.Td ta="right">{pct(c.best_baseline_test_f1)}</Table.Td>
                {real.map((l) => {
                  const p = pointsOf(curve, l.mode).find((q) => q.horizon_h === c.horizon_h)
                  return (
                    <Table.Td key={l.mode} ta="right" fw={p?.gap_positive ? 600 : 400}>
                      {p ? (
                        <>
                          {pct(p.model_test_f1)}, {fmtSigned(pp(p.gap))} ({fmtSigned(pp(p.gap_ci_lo))} …{' '}
                          {fmtSigned(pp(p.gap_ci_hi))})
                        </>
                      ) : (
                        '—'
                      )}
                    </Table.Td>
                  )
                })}
                {assumed && (
                  <Table.Td ta="right" c="dimmed">
                    {a ? pct(a.model_test_f1) : '—'}
                  </Table.Td>
                )}
              </Table.Tr>
            )
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )
}
