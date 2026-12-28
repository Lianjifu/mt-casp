/**
 * 作业详情。
 *
 * **五个 Tab 各管一件事**——概览看参数与结果、时间线看状态怎么走的、
 * 产物与日志看文件、历史尝试看重试、用量看这次烧了多少机时。
 *
 * **页头先回答"到哪一步了"**——阶段进度条与实时时长放在 Tab 之前，
 * 用户不用点进任何一页就知道这个作业在哪儿、跑了多久。
 */

import { Space, Tabs, Tooltip, Typography } from 'antd'
import { useParams } from 'react-router-dom'

import { useJob } from '@/api/jobs'
import { Page } from '@/components/common/Page'
import { StatusTag } from '@/components/common/StatusTag'
import { failureCategoryLabel } from '@/constants/status'
import { useNow } from '@/hooks/useNow'
import { ArtifactsPanel } from './ArtifactsPanel'
import { AttemptsPanel } from './AttemptsPanel'
import { JobActions } from './JobActions'
import { JobOverview } from './JobOverview'
import { JobStageProgress } from './JobStageProgress'
import { JobUsagePanel } from './JobUsagePanel'
import { TimelinePanel } from './TimelinePanel'

/** 时长——**运行中的作业每 10 秒重算**，不然数字会停在打开页面的那一刻。 */
function formatDuration(
  from: string | null | undefined,
  to: string | null | undefined,
  now: number,
): string {
  if (!from) {
    return '—'
  }
  const start = new Date(from).getTime()
  const end = to ? new Date(to).getTime() : now
  const seconds = Math.max(0, Math.round((end - start) / 1000))
  if (seconds < 60) return `${seconds} 秒`
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`
  return `${(seconds / 3600).toFixed(1)} 小时`
}

export function JobDetailPage() {
  const { jobId = '' } = useParams()
  const job = useJob(jobId)
  const now = useNow(10_000)

  if (job.isLoading) {
    return <Page title="作业详情" description="加载中…" />
  }

  if (job.error || !job.data) {
    return <Page title="作业详情" description="作业不存在，或你没有访问权限。" />
  }

  const record = job.data

  return (
    <Page
      title={
        <Space>
          {record.name ?? '未命名作业'}
          <StatusTag status={record.status} />
        </Space>
      }
      description={
        <Space size={12} wrap>
          <Tooltip title="复制作业 ID">
            <Typography.Text copyable={{ text: record.id }} style={{ fontSize: 12 }}>
              {record.id.slice(0, 8)}
            </Typography.Text>
          </Tooltip>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            优先级 {record.priority}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            创建于{' '}
            {record.created_at ? new Date(record.created_at).toLocaleString('zh-CN') : '—'}
          </Typography.Text>
        </Space>
      }
      actions={<JobActions job={record} />}
    >
      {record.error_message ? (
        <div className="job-alert" role="alert">
          <Typography.Text strong type="danger">
            {record.error_code ? failureCategoryLabel(record.error_code) : '失败'}
          </Typography.Text>
          <Typography.Text type="danger">{record.error_message}</Typography.Text>
        </div>
      ) : null}

      <div className="job-stage">
        <JobStageProgress job={record} />
        <div className="job-stage__facts">
          <Fact label="排队" value={formatDuration(record.queued_at, record.started_at, now)} />
          <Fact label="运行" value={formatDuration(record.started_at, record.finished_at, now)} />
          <Fact label="总耗时" value={formatDuration(record.queued_at, record.finished_at, now)} />
        </div>
      </div>

      <Tabs
        defaultActiveKey="overview"
        items={[
          { key: 'overview', label: '概览', children: <JobOverview job={record} /> },
          { key: 'timeline', label: '时间线', children: <TimelinePanel jobId={record.id} /> },
          {
            key: 'artifacts',
            label: '产物与日志',
            children: <ArtifactsPanel jobId={record.id} />,
          },
          { key: 'attempts', label: '历史尝试', children: <AttemptsPanel job={record} /> },
          { key: 'usage', label: '用量', children: <JobUsagePanel jobId={record.id} /> },
        ]}
      />
    </Page>
  )
}

/** 页头下的一条事实——**标签小、数字大**。 */
function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="job-fact">
      <span className="job-fact__label">{label}</span>
      <span className="job-fact__value tabular">{value}</span>
    </div>
  )
}
