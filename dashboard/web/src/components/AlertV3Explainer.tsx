import { Box, Drawer, Group, SimpleGrid, Stack, Text } from '@mantine/core'
import { useMemo, type ReactNode } from 'react'
import type { AlertV3Explanation } from '../api/alerts'
import { fmtNum, fmtSigned } from '../format'
import { INK, SERIES } from '../theme'
import { fullHour, pct, viDecimals } from './AlertV3Utils'
import { LevelLabel } from './AlertV3LevelMatrix'
import { LEVEL_COLORS, LEVEL_NAMES } from './AlertV3Levels'
import { Chart } from './Chart'

// Diverging pair (red ↔ blue): a group that pushes the forecast up is red, one that pulls it down
// is blue. The signed label at each bar end carries the same information.
const UP = SERIES.red
const DOWN = SERIES.blue

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Stack gap={4}>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      {children}
    </Stack>
  )
}

type Props = {
  opened: boolean
  /** Kept while the drawer slides out, so the content does not vanish mid-transition. */
  data: AlertV3Explanation | null
  onClose: () => void
}

/**
 * Side panel: why the +3 … +24 h model forecast Cam/Đỏ for one hour — group contributions in
 * percentage points and the API's sentence. Non-modal, so another hour can be clicked meanwhile.
 */
export function AlertV3Explainer({ opened, data, onClose }: Props) {
  const option = useMemo(() => {
    if (!data) return null
    // Largest push at the top: ECharts draws category axes bottom-up, so reverse the rank order.
    const groups = [...data.groups].sort((a, b) => b.rank - a.rank)
    const extent = Math.max(5, ...groups.map((g) => Math.abs(g.contribution_pp)))
    const bound = Math.ceil((extent * 1.3) / 10) * 10
    return {
      tooltip: {
        trigger: 'item',
        confine: true,
        extraCssText: 'max-width: 280px; white-space: normal; border-radius: 8px;',
        formatter: (p: { dataIndex: number }) => {
          const g = groups[p.dataIndex]
          return g ? `<b>${g.group_vi}</b><br/>${viDecimals(g.sentence_vi)}` : ''
        },
      },
      grid: { left: 4, right: 12, top: 4, bottom: 24, containLabel: true },
      xAxis: {
        type: 'value',
        min: -bound,
        max: bound,
        axisLabel: { formatter: (v: number) => (v === 0 ? '0' : fmtSigned(v, 0)) },
      },
      yAxis: {
        type: 'category',
        data: groups.map((g) => g.group_vi),
        axisLine: { show: false },
        axisLabel: { width: 130, overflow: 'break', color: INK.secondary, fontSize: 11, lineHeight: 14 },
      },
      series: [
        {
          type: 'bar',
          barWidth: 12,
          data: groups.map((g) => ({
            value: g.contribution_pp,
            itemStyle: {
              color: g.contribution_pp >= 0 ? UP : DOWN,
              borderRadius: g.contribution_pp >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4],
            },
            label: {
              show: true,
              position: g.contribution_pp >= 0 ? 'right' : 'left',
              formatter: () => fmtSigned(g.contribution_pp),
              color: INK.primary,
              fontSize: 11,
            },
          })),
          markLine: {
            symbol: 'none',
            silent: true,
            label: { show: false },
            lineStyle: { color: INK.axis, type: 'solid', width: 1 },
            data: [{ xAxis: 0 }],
          },
        },
      ],
    }
  }, [data])

  const level = data?.pred_level ?? null
  return (
    <Drawer
      opened={opened}
      onClose={onClose}
      position="right"
      size={460}
      withOverlay={false}
      lockScroll={false}
      trapFocus={false}
      closeOnClickOutside={false}
      shadow="xl"
      title={
        <Group gap={8} wrap="nowrap">
          <Text fw={650}>Vì sao mô hình báo</Text>
          <LevelLabel level={level} />
        </Group>
      }
    >
      {data && option && (
        <Stack gap="lg">
          <Text size="sm" c="dimmed">
            {data.station_name} · báo lúc {fullHour(data.origin_time, true)} cho {fullHour(data.target_time)} (
            {data.horizon_h} giờ sau)
          </Text>

          <SimpleGrid cols={3} spacing="md">
            <Fact label="PM2.5 lúc báo">
              <Text fw={650} className="tabular">
                {fmtNum(data.pm25_at_origin, 0)}{' '}
                <Text span size="xs" c="dimmed" fw={400}>
                  µg/m³
                </Text>
              </Text>
            </Fact>
            <Fact label="Mô hình báo">
              <LevelLabel level={level} />
              <Text size="xs" c="dimmed" className="tabular">
                {data.target_label_vi} {pct(data.p_target, 0)}
              </Text>
            </Fact>
            <Fact label="Thực tế">
              <LevelLabel level={data.y_level_vi ? LEVEL_NAMES.indexOf(data.y_level_vi as (typeof LEVEL_NAMES)[number]) : null} />
              <Text size="xs" c="dimmed" className="tabular">
                PM2.5 {fmtNum(data.pm25_target, 0)} µg/m³
              </Text>
            </Fact>
          </SimpleGrid>

          {data.summary_vi && (
            <Box
              px="md"
              py="sm"
              style={{
                borderRadius: 8,
                background: 'var(--mantine-color-gray-0)',
                borderLeft: `3px solid ${level != null ? LEVEL_COLORS[level] : INK.border}`,
              }}
            >
              <Text size="sm">{viDecimals(data.summary_vi)}</Text>
            </Box>
          )}

          <Box>
            <Text size="sm" fw={600}>
              Đóng góp vào {data.target_label_vi} (điểm %)
            </Text>
            <Group gap="md" mt={4} mb={4}>
              <Group gap={6} wrap="nowrap">
                <Box w={10} h={10} style={{ borderRadius: 2, background: UP }} aria-hidden />
                <Text size="xs">đẩy lên</Text>
              </Group>
              <Group gap={6} wrap="nowrap">
                <Box w={10} h={10} style={{ borderRadius: 2, background: DOWN }} aria-hidden />
                <Text size="xs">kéo xuống</Text>
              </Group>
            </Group>
            <Chart
              option={option}
              height={40 * data.groups.length + 30}
              label={`Đóng góp của ${data.groups.length} nhóm yếu tố: ${data.groups
                .map((g) => `${g.group_vi} ${fmtSigned(g.contribution_pp)} điểm`)
                .join('; ')}.`}
            />
          </Box>

          <Text size="xs" c="dimmed">
            So với lúc nhóm đó như một giờ bình thường cùng trạm, cùng mùa. Đây là cách mô hình phản ứng, không phải nguyên
            nhân trong khí quyển.
          </Text>
        </Stack>
      )}
    </Drawer>
  )
}
