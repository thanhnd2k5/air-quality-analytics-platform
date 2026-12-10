import { Text } from '@mantine/core'
import { useEffect, useState } from 'react'
import { fetchEpisodeEnd, type EpisodeEndAnswer } from '../api/episodeEnd'
import { fmtNum } from '../format'
import { fullHour, viDecimals } from './AlertV3Utils'

type Props = {
  station: number
  /** Local hour the user clicked ("2016-12-20T14:00:00"); null = nothing picked yet. */
  time: string | null
  threshold: number
}

function hours(h: number | null, beyond: boolean | null, max: number) {
  if (h == null) return '—'
  return beyond ? `hơn ${fmtNum(max, 0)}` : fmtNum(h, 0)
}

function actualText(a: EpisodeEndAnswer) {
  if (a.actual_remaining_h != null) return `thực tế: ${fmtNum(a.actual_remaining_h, 0)} giờ`
  const seen = a.known_ongoing_h ?? 0
  const why = a.censor_reason === 'split_end' ? 'hết tập kiểm tra' : 'máy đo mất số liệu'
  return `thực tế: chưa rõ (còn ≥ ${fmtNum(seen + 1, 0)} giờ, ${why})`
}

/**
 * H3b, one line under the hourly chart: when the station is in a PM2.5 episode at the clicked
 * hour, the expected hours until it drops below the threshold, the interval, the main reason
 * and, on test data, what actually happened.
 */
export function EpisodeEndNote({ station, time, threshold }: Props) {
  const [answer, setAnswer] = useState<{ key: string; data: EpisodeEndAnswer | null; error: string | null } | null>(
    null,
  )
  const key = `${station}|${time}`

  useEffect(() => {
    if (!time) return
    let cancelled = false
    const k = `${station}|${time}`
    fetchEpisodeEnd(station, time)
      .then((data) => {
        if (!cancelled) setAnswer({ key: k, data, error: null })
      })
      .catch((err: unknown) => {
        if (!cancelled) setAnswer({ key: k, data: null, error: err instanceof Error ? err.message : String(err) })
      })
    return () => {
      cancelled = true
    }
  }, [station, time])

  if (!time) {
    return (
      <Text size="sm" c="dimmed" mt="sm">
        Bấm vào một giờ có PM2.5 ≥ {fmtNum(threshold, 0)} trên biểu đồ để xem dự kiến bao giờ đợt ô nhiễm hết.
      </Text>
    )
  }
  const current = answer?.key === key ? answer : null
  if (!current) {
    return (
      <Text size="sm" c="dimmed" mt="sm">
        {fullHour(time, true)} · đang tính…
      </Text>
    )
  }
  if (current.error || !current.data) {
    return (
      <Text size="sm" c="dimmed" mt="sm">
        {fullHour(time, true)} · không tải được dự kiến: {current.error}
      </Text>
    )
  }
  const a = current.data
  if (!a.in_episode) {
    return (
      <Text size="sm" c="dimmed" mt="sm">
        {fullHour(time, true)} · {a.message}
      </Text>
    )
  }
  const max = a.max_horizon_h
  return (
    <Text size="sm" mt="sm" className="tabular" aria-live="polite">
      <b>{fullHour(time, true)}</b> · Dự kiến hết sau khoảng{' '}
      <b>{hours(a.pred_median_h, a.pred_median_beyond, max)} giờ</b> ({hours(a.pred_lo_h, false, max)}–
      {hours(a.pred_hi_h, a.pred_hi_beyond, max)} giờ) · lý do chính: {a.reason_vi ? viDecimals(a.reason_vi) : '—'} ·{' '}
      {actualText(a)}
    </Text>
  )
}
