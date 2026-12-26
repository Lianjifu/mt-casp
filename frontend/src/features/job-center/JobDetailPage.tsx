/**
 * 任务详情。
 *
 * 六个 Tab 里没有"用量"——后端没有按任务查用量的接口，
 * 核时与卡时在 `/usage` 按项目看。这里不编造数据。
 */

import { Space, Tabs } from 'antd'
import { useParams } from 'react-router-dom'

import { useJob } from '@/api/jobs'
import { PageHeader } from '@/components/common/PageHeader'
import { StatusTag } from '@/components/common/StatusTag'
import { ArtifactsPanel } from './ArtifactsPanel'
import { AttemptsPanel } from './AttemptsPanel'
import { JobActions } from './JobActions'
import { JobOverview } from './JobOverview'
import { TimelinePanel } from './TimelinePanel'

export function JobDetailPage() {
  const { jobId = '' } = useParams()
  const job = useJob(jobId)

  if (job.isLoading) {
    return <PageHeader title="任务详情" description="加载中…" />
  }

  if (job.error || !job.data) {
    return (
      <PageHeader title="任务详情" description="任务不存在，或你没有访问权限。" />
    )
  }

  const record = job.data

  return (
    <>
      <PageHeader
        title={
          <Space>
            {record.name ?? '未命名任务'}
            <StatusTag status={record.status} />
          </Space>
        }
        description={
          <span>
            {record.id} · 优先级 {record.priority} · 创建于{' '}
            {record.created_at ? new Date(record.created_at).toLocaleString('zh-CN') : '—'}
          </span>
        }
        extra={<JobActions job={record} />}
      />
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
        ]}
      />
    </>
  )
}
