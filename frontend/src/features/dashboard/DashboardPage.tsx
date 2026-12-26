/**
 * 工作台。
 *
 * **只放入口与余量**——工作台不是控制台，具体数据在各自页面看。
 */

import { Card, Col, List, Row, Space, Statistic, Tag, Typography } from 'antd'
import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'

import { useBatches } from '@/api/batches'
import { useJobs } from '@/api/jobs'
import { useProjects } from '@/api/projects'
import { useQuotas } from '@/api/quotas'
import { StatusTag } from '@/components/common/StatusTag'

const ACTIVE = ['CREATED', 'VALIDATING', 'QUEUED', 'DISPATCHING', 'SUBMITTED', 'RUNNING', 'COLLECTING']

export function DashboardPage() {
  const navigate = useNavigate()
  const projects = useProjects()
  const jobs = useJobs({ limit: 20 })
  const batches = useBatches({ limit: 5 })
  const quotas = useQuotas()

  const activeJobs = useMemo(
    () => (jobs.data?.items ?? []).filter((job) => ACTIVE.includes(job.status)),
    [jobs.data],
  )

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <Card size="small" hoverable onClick={() => navigate('/jobs')}>
            <Statistic title="活跃任务" value={activeJobs.length} suffix="个" />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" hoverable onClick={() => navigate('/projects')}>
            <Statistic title="我的项目" value={projects.data?.items.length ?? 0} suffix="个" />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" hoverable onClick={() => navigate('/batches')}>
            <Statistic title="批次" value={batches.data?.items.length ?? 0} suffix="个" />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" hoverable onClick={() => navigate('/usage')}>
            <Statistic
              title="剩余可提交并发"
              value={quotas.data?.remaining_concurrent_jobs ?? '—'}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card size="small" title="进行中的任务" extra={<a onClick={() => navigate('/jobs')}>全部</a>}>
            <List
              size="small"
              dataSource={activeJobs.slice(0, 8)}
              locale={{ emptyText: '当前没有进行中的任务' }}
              renderItem={(job) => (
                <List.Item
                  style={{ cursor: 'pointer' }}
                  onClick={() => navigate(`/jobs/${job.id}`)}
                >
                  <Space>
                    <StatusTag status={job.status} />
                    <span>{job.name ?? job.id.slice(0, 8)}</span>
                  </Space>
                  <Tag>优先级 {job.priority}</Tag>
                </List.Item>
              )}
            />
          </Card>
        </Col>
        <Col span={12}>
          <Card size="small" title="最近批次" extra={<a onClick={() => navigate('/batches')}>全部</a>}>
            <List
              size="small"
              dataSource={batches.data?.items ?? []}
              locale={{ emptyText: '还没有批次' }}
              renderItem={(batch) => (
                <List.Item
                  style={{ cursor: 'pointer' }}
                  onClick={() => navigate(`/batches/${batch.id}`)}
                >
                  <Space>
                    <StatusTag status={batch.status} kind="batch" />
                    <span>{batch.name}</span>
                  </Space>
                  <Typography.Text type="secondary">
                    {batch.success_count}/{batch.total_count}
                  </Typography.Text>
                </List.Item>
              )}
            />
          </Card>
        </Col>
      </Row>
    </div>
  )
}
