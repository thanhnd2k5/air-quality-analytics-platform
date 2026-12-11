import { SegmentedControl, Stack } from '@mantine/core'
import { useState } from 'react'
import type { QualityMode } from '../api/quality'
import { PageHeader } from '../components/PageHeader'
import { GuardianNotificationTable } from '../components/GuardianNotificationTable'
import { QualityMonitor } from '../components/QualityMonitor'
import { Recommendations } from '../components/Recommendations'

const MODES = [
  { value: 'causal', label: 'Cảnh báo tức thời' },
  { value: 'offline', label: 'Duyệt lại' },
]

/** v3 "Máy đo hỏng": each station's PM2.5 checked hour by hour against a virtual station. */
export function SensorFaultPage() {
  const [mode, setMode] = useState<QualityMode>('causal')
  return (
    <Stack gap="lg">
      <PageHeader
        title="Máy đo hỏng"
        description="Máy đo có lúc hỏng: mỗi giờ, so số đo của từng trạm với trạm ảo."
        actions={
          <SegmentedControl
            size="sm"
            data={MODES}
            value={mode}
            onChange={(v) => setMode(v as QualityMode)}
            aria-label="Chế độ phát hiện"
          />
        }
      />
      <QualityMonitor mode={mode} beforeGuide={<Recommendations page="may-do-hong" />} />
      <GuardianNotificationTable />
    </Stack>
  )
}
