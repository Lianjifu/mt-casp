/**
 * 状态标签。
 *
 * **状态色同时配图标与文字**——不单靠颜色区分（无障碍要求）。
 */

import {
  CheckCircleFilled,
  CloseCircleFilled,
  LoadingOutlined,
  MinusCircleFilled,
  WarningFilled,
} from '@ant-design/icons'
import { Tag } from 'antd'
import type { CSSProperties } from 'react'

import {
  batchStatusMeta,
  jobStatusMeta,
  sessionStatusMeta,
  stepStatusMeta,
  workflowStatusMeta,
} from '@/constants/status'

const ACTIVE_ICON = <LoadingOutlined style={{ fontSize: 12 }} />
const SUCCESS_ICON = <CheckCircleFilled style={{ fontSize: 12 }} />
const ERROR_ICON = <CloseCircleFilled style={{ fontSize: 12 }} />
const WARN_ICON = <WarningFilled style={{ fontSize: 12 }} />
const NEUTRAL_ICON = <MinusCircleFilled style={{ fontSize: 12 }} />

function iconFor(color: string) {
  switch (color) {
    case 'success':
      return SUCCESS_ICON
    case 'error':
      return ERROR_ICON
    case 'warning':
      return WARN_ICON
    case 'processing':
      return ACTIVE_ICON
    default:
      return NEUTRAL_ICON
  }
}

/** 活跃状态带脉冲——列表里一眼能看出还在跑的作业。 */
const pulseStyle: CSSProperties = {
  animation: 'mtcasp-pulse 1.6s ease-in-out infinite',
}

export function StatusTag({
  status,
  kind = 'job',
}: {
  status: string
  kind?: 'job' | 'batch' | 'session' | 'workflow' | 'step'
}) {
  const meta =
    kind === 'job'
      ? jobStatusMeta(status)
      : kind === 'session'
        ? sessionStatusMeta(status)
        : kind === 'workflow'
          ? workflowStatusMeta(status)
          : kind === 'step'
            ? stepStatusMeta(status)
            : batchStatusMeta(status)
  return (
    <Tag color={meta.color} icon={iconFor(meta.color)} style={meta.pulsing ? pulseStyle : undefined}>
      {meta.label}
    </Tag>
  )
}
