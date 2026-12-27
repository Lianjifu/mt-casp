/**
 * 工作台。
 *
 * **回答三个问题**：现在有什么在跑、我还有多少额度、最近发生了什么。
 * 具体数据在各自页面看，这里只给入口与余量。
 */

import { ClockCircleOutlined, DatabaseOutlined, FolderOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { Card, Col, List, Progress, Row, Space, Tag, Typography } from 'antd'
import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'

import { useBatches } from '@/api/batches'
import { useJobs } from '@/api/jobs'
import { useProjects } from '@/api/projects'
import { useQuotas } from '@/api/quotas'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'

const ACTIVE = ['CREATED', 'VALIDATING', 'QUEUED', 'DISPATCHING', 'SUBMITTED', 'RUNNING', 'COLLECTING']

export function DashboardPage() {
  const navigate = useNavigate()
  const projects = useProjects()
  const jobs = useJobs({ limit: 50 })
  const batches = useBatches({ limit: 5 })
  const quotas = useQuotas()

  const items = useMemo(() => jobs.data?.items ?? [], [jobs.data])

  const activeJobs = useMemo(() => items.filter((job) => ACTIVE.includes(job.status)), [items])
  const failedJobs = useMemo(() => items.filter((job) => job.status === 'FAILED'), [items])
  const finishedJobs = useMemo(() => items.filter((job) => job.status === 'SUCCEEDED'), [items])

  /** 成功率——分母是已结束的作业，还在跑的不算。 */
  const successRate = useMemo(() => {
    const done = finishedJobs.length + failedJobs.length
    if (done === 0) {
      return null
    }
    return Math.round((finishedJobs.length / done) * 100)
  }, [finishedJobs, failedJobs])

  /** 排队压力——排队中的作业占活跃作业的比例。 */
  const queuePressure = useMemo(() => {
    if (activeJobs.length === 0) {
      return null
    }
    const queued = activeJobs.filter((job) => job.status === 'QUEUED').length
    return Math.round((queued / activeJobs.length) * 100)
  }, [activeJobs])

  const quota = quotas.data
  const remaining = quota?.remaining_concurrent_jobs

  return (
    <Page
      title="工作台"
      description="平台运行概览——在跑的作业、可用额度与最近的批次。"
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard
            title="运行中的作业"
            value={activeJobs.length}
            suffix="个"
            hint={queuePressure !== null ? `${queuePressure}% 在排队` : undefined}
            onClick={() => navigate('/jobs')}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="成功率"
            value={successRate ?? '—'}
            suffix={successRate !== null ? '%' : undefined}
            hint={failedJobs.length > 0 ? `${failedJobs.length} 个失败` : '已结束的作业'}
            onClick={() => navigate('/jobs')}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="我的项目"
            value={projects.data?.items.length ?? 0}
            suffix="个"
            onClick={() => navigate('/projects')}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="剩余可提交并发"
            value={remaining ?? '—'}
            hint="配额未配置则不限"
            onClick={() => navigate('/usage')}
          />
        </Col>
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={14}>
          <Card
            size="small"
            className="app-card"
            title="进行中的作业"
            extra={<a onClick={() => navigate('/jobs')}>全部</a>}
          >
            {activeJobs.length === 0 ? (
              <EmptyState description="当前没有进行中的作业" />
            ) : (
              <List
                size="small"
                dataSource={activeJobs.slice(0, 8)}
                renderItem={(job) => (
                  <List.Item
                    className="clickable-row"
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
            )}
          </Card>
        </Col>

        <Col xs={24} lg={10}>
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Card
              size="small"
              className="app-card"
              title="最近批次"
              extra={<a onClick={() => navigate('/batches')}>全部</a>}
            >
              {(batches.data?.items ?? []).length === 0 ? (
                <EmptyState description="还没有批次" />
              ) : (
                <List
                  size="small"
                  dataSource={batches.data?.items ?? []}
                  renderItem={(batch) => (
                    <List.Item
                      className="clickable-row"
                      onClick={() => navigate(`/batches/${batch.id}`)}
                    >
                      <Space>
                        <StatusTag status={batch.status} kind="batch" />
                        <span>{batch.name}</span>
                      </Space>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {batch.success_count}/{batch.total_count}
                      </Typography.Text>
                    </List.Item>
                  )}
                />
              )}
            </Card>

            <Card size="small" className="app-card" title="配额余量">
              <QuotaRow
                icon={<ThunderboltOutlined />}
                label="并发作业"
                used={quota?.active_jobs ?? 0}
                limit={quota?.max_concurrent_jobs ?? 0}
              />
              <QuotaRow
                icon={<DatabaseOutlined />}
                label="内存"
                used={quota?.used_mem_mb ?? 0}
                limit={quota?.max_mem_mb ?? 0}
                unit="MB"
              />
              <QuotaRow
                icon={<FolderOutlined />}
                label="CPU 核数"
                used={quota?.used_cpu_cores ?? 0}
                limit={quota?.max_cpu_cores ?? 0}
                unit="核"
              />
              <QuotaRow
                icon={<ClockCircleOutlined />}
                label="周期核时"
                used={quota?.used_core_hours_period ?? 0}
                limit={quota?.max_core_hours_period ?? 0}
                unit="h"
              />
            </Card>
          </Space>
        </Col>
      </Row>
    </Page>
  )
}

/** 配额余量一行。**上限为 0 表示不限**——这时不画进度条。 */
function QuotaRow({
  icon,
  label,
  used,
  limit,
  unit = '',
}: {
  icon: React.ReactNode
  label: string
  used: number
  limit: number
  unit?: string
}) {
  const unlimited = limit <= 0
  const percent = unlimited ? 0 : Math.min(100, Math.round((used / limit) * 100))
  return (
    <div style={{ marginBottom: 12 }}>
      <Space style={{ width: '100%', justifyContent: 'space-between' }} size={8}>
        <Typography.Text style={{ fontSize: 13 }}>
          <Space size={6}>
            {icon}
            {label}
          </Space>
        </Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {used}
          {unit}
          {unlimited ? ' / 不限' : ` / ${limit}${unit}`}
        </Typography.Text>
      </Space>
      {unlimited ? (
        <div style={{ height: 4, borderRadius: 999, background: 'var(--surface-active)', marginTop: 6 }} />
      ) : (
        <Progress
          percent={percent}
          showInfo={false}
          size="small"
          strokeColor={percent >= 90 ? 'var(--danger)' : 'var(--brand-500)'}
          style={{ marginTop: 2 }}
        />
      )}
    </div>
  )
}
