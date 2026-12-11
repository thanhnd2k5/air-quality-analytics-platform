// "Nên làm gì" card, shared by the analysis pages. Items and numbers come from
// /api/recommendations (scripts/build_recommendations.py reads them from the artifacts).
import { ActionIcon, Anchor, Badge, Box, Group, Paper, Skeleton, Stack, Text, Tooltip } from '@mantine/core'
import { IconInfoCircle } from '@tabler/icons-react'
import { useEffect, useState } from 'react'
import {
  fetchRecommendations,
  type Recommendation,
  type RecommendationPage,
  type RecommendationPageKey,
} from '../api/recommendations'
import { INK } from '../theme'
import { TIP_EVENTS as FOCUS_TIP } from './AlertV3Utils'

/** Items shown before "Xem thêm". */
const SHOWN = 3

const AUDIENCE_COLOR: Record<string, string> = {
  'Chính quyền thành phố': 'brand',
  'Trung tâm quan trắc': 'teal',
  'Trường học / người dân': 'orange',
  'Nhóm phân tích dữ liệu': 'violet',
}

const WEAK_HINT = 'Bằng chứng còn yếu: khoảng tin cậy chứa 0, chỉ là giới hạn trên, hoặc chỉ một ca.'

/** Firm items first; the API order is kept inside each group. */
function strongestFirst(items: Recommendation[]) {
  return [...items.filter((it) => it.strength !== 'gợi ý'), ...items.filter((it) => it.strength === 'gợi ý')]
}

function Row({ it }: { it: Recommendation }) {
  const weak = it.strength === 'gợi ý'
  return (
    <Box component="li" style={{ display: 'flex', alignItems: 'center', gap: 12, minHeight: 30 }}>
      <Box w={168} style={{ flex: 'none' }} visibleFrom="sm">
        <Badge size="sm" color={AUDIENCE_COLOR[it.audience] ?? 'gray'}>
          {it.audience}
        </Badge>
      </Box>
      <Text size="sm" c={INK.primary} style={{ flex: 1, minWidth: 0 }}>
        <Text span inherit hiddenFrom="sm" c="dimmed">
          {it.audience}:{' '}
        </Text>
        {it.action}
        {weak && (
          <Tooltip label={WEAK_HINT} multiline w={260} events={FOCUS_TIP}>
            <Text span size="xs" c="dimmed" ml={6} tabIndex={0} style={{ cursor: 'help', whiteSpace: 'nowrap' }}>
              · gợi ý
            </Text>
          </Tooltip>
        )}
        <Tooltip
          label={
            <>
              Vì: {it.reason}
              <Text span inherit display="block" mt={4} opacity={0.75}>
                Nguồn: {it.source}
              </Text>
            </>
          }
          multiline
          w={340}
          events={FOCUS_TIP}
        >
          <ActionIcon
            variant="subtle"
            color="gray"
            size="xs"
            ml={4}
            aria-label={`Vì sao: ${it.reason}`}
            style={{ verticalAlign: 'middle', display: 'inline-flex' }}
          >
            <IconInfoCircle size={14} stroke={1.6} />
          </ActionIcon>
        </Tooltip>
      </Text>
    </Box>
  )
}

/** `hide`: actions starting with one of these texts are left out of this page's card (presentation choice). */
export function Recommendations({ page, hide = [] }: { page: RecommendationPageKey; hide?: string[] }) {
  const [loaded, setLoaded] = useState<{ page: string; data: RecommendationPage | null; error: boolean } | null>(null)
  const [more, setMore] = useState(false)

  useEffect(() => {
    let alive = true
    fetchRecommendations(page)
      .then((data) => alive && setLoaded({ page, data, error: false }))
      .catch(() => alive && setLoaded({ page, data: null, error: true }))
    return () => {
      alive = false
    }
  }, [page])

  const current = loaded?.page === page ? loaded : null
  const items = strongestFirst((current?.data?.items ?? []).filter((it) => !hide.some((h) => it.action.startsWith(h))))
  const shown = more ? items : items.slice(0, SHOWN)
  const rest = items.length - SHOWN

  return (
    <Paper withBorder px="lg" py="md" component="section" aria-label="Nên làm gì">
      <Text size="sm" fw={600} mb={6}>
        Nên làm gì
      </Text>
      {!current ? (
        <Stack gap={6} aria-busy="true">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} h={22} />
          ))}
        </Stack>
      ) : current.error || items.length === 0 ? (
        <Text size="sm" c="dimmed">
          Chưa tải được khuyến nghị.
        </Text>
      ) : (
        <>
          <Stack component="ul" gap={2} m={0} p={0} style={{ listStyle: 'none' }}>
            {shown.map((it) => (
              <Row key={`${it.audience}|${it.action}`} it={it} />
            ))}
          </Stack>
          {rest > 0 && (
            <Group mt={4}>
              <Anchor component="button" type="button" size="xs" onClick={() => setMore((m) => !m)} aria-expanded={more}>
                {more ? 'Thu gọn' : `Xem thêm (${rest})`}
              </Anchor>
            </Group>
          )}
        </>
      )}
    </Paper>
  )
}
