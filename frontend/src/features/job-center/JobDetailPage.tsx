/**
 * 任务详情。
 *
 * **五个 Tab 各管一件事**——概览看参数与结果、时间线看状态怎么走的、
 * 产物与日志看文件、历史尝试看重试、用量看这次烧了多少机时。
 */

import { Space, Tabs, Typography } from 'antd'
import { useParams } from 'react-router-dom'

import { useJob } from '@/api/jobs'
import { Page } from '@/components/common/Page'
import { StatusTag } from '@/components/common/StatusTag'
import { failureCategoryLabel } from '@/constants/status'
import { ArtifactsPanel } from './ArtifactsPanel'
import { AttemptsPanel } from './AttemptsPanel'
import { JobActions } from './JobActions'
import { JobOverview } from './JobOverview'
import { JobUsagePanel } from './JobUsagePanel'
import { TimelinePanel } from './TimelinePanel'

export function JobDetailPage() {
  const { jobId = '' } = useParams()
  const job = useJob(jobId)

  if (job.isLoading) {
    return <Page title="任务详情" description="加载中…" />
  }

  if (job.error || !job.data) {
    return <Page title="任务详情" description="任务不存在，或你没有访问权限。" />
  }

  const record = job.data

  return (
    <Page
      title={
        <Space>
          {record.name ?? '未命名任务'}
          <StatusTag status={record.status} />
        </Space>
      }
      description={
        <Space size={12} wrap>
          <Typography.Text copyable={{ text: record.id }} style={{ fontSize: 12 }}>
            {record.id.slice(0, 8)}
          </Typography.Text>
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
