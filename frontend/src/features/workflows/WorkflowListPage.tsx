/**
 * 工作流列表。
 *
 * **工作流不是新的一等资源**——每一步都是普通作业。
 * 这里展示的是"这次编排跑得怎么样"，不是步骤的细节。
 *
 * **列表用游标分页**——游标是不透明的，前端翻页翻不到第 51 次编排。
 * 状态筛选交给后端，前端筛只能筛已加载的那一页。
 */

import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Progress, Select, Space, Tag, Typography } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { stepStatusMeta, workflowStatusMeta } from '@/constants/status'

/** 工作流运行状态——与后端 `WorkflowRunStatus` 一致。 */
const WORKFLOW_STATUSES = ['RUNNING', 'DONE', 'FAILED', 'CANCELLED']

export function WorkflowListPage() {
  const navigate = useNavigate()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [status, setStatus] = useState<string | undefined>()
  const projects = useProjects()
  const [hasActive, setHasActive] = useState(false)

  const page = useCursorPage<{
    id: string
    project_id: string
    name: string | null
    status: string
    definition_version: number
    created_at: string | null
    steps?: { status: string }[]
    status_distribution?: Record<string, number>
  }>('/api/v1/workflows', {
    query: { project_id: projectId, status },
    limit: 50,
    // **有工作流在跑就勤快点**——步骤在后台推进，状态一直在变
    pollInterval: hasActive ? 5_000 : 15_000,
  })
  const items = page.items

  useEffect(() => {
    setHasActive(items.some((item) => item.status === 'RUNNING'))
  }, [items])

  const totals = useMemo(() => {
    const running = items.filter((item) => item.status === 'RUNNING').length
    const done = items.filter((item) => item.status === 'DONE').length
    const failed = items.filter((item) => item.status === 'FAILED').length
    const steps = items.reduce((sum, item) => sum + (item.steps?.length ?? 0), 0)
    return { running, done, failed, steps }
  }, [items])

  const projectName = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  const hasFilter = Boolean(projectId) || Boolean(status)

  function clearFilters() {
    setProjectId(undefined)
    setStatus(undefined)
  }

  /** 步骤进度——已落终态的步骤占总步骤的比例。 */
  function progressOf(item: (typeof items)[number]): number {
    const steps = item.steps ?? []
    if (steps.length === 0) {
      return 0
    }
    const finished = steps.filter((step) =>
      ['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(step.status),
    ).length
    return Math.round((finished / steps.length) * 100)
  }

  return (
    <Page
      title="工作流引擎"
      description="把多个模板串成有依赖的流水线；每一步都是普通作业，走同一套调度与计量。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={page.refresh} loading={page.refreshing}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/workflows/new')}>
            新建工作流
          </Button>
        </Space>
      }
      filters={
        <>
          <Select
            allowClear
            placeholder="全部项目"
            style={{ minWidth: 200 }}
            value={projectId}
            onChange={setProjectId}
            options={(projects.data?.items ?? []).map((project) => ({
              value: project.id,
              label: project.name,
            }))}
          />
          <Select
            allowClear
            placeholder="全部状态"
            style={{ minWidth: 160 }}
            value={status}
            onChange={setStatus}
            options={WORKFLOW_STATUSES.map((item) => ({
              value: item,
              label: workflowStatusMeta(item).label,
            }))}
          />
          {hasFilter ? (
            <Button type="link" onClick={clearFilters}>
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <div className="job-stats">
        <StatCard
          title="工作流"
          value={items.length}
          suffix="个"
          hint="已加载"
          onClick={clearFilters}
        />
        <StatCard
          title="运行中"
          value={totals.running}
          suffix="个"
          valueStyle={totals.running > 0 ? { color: 'var(--info)' } : undefined}
          onClick={
            totals.running > 0 || status === 'RUNNING' ? () => setStatus('RUNNING') : undefined
          }
        />
        <StatCard
          title="已完成"
          value={totals.done}
          suffix="个"
          valueStyle={totals.done > 0 ? { color: 'var(--success)' } : undefined}
          onClick={totals.done > 0 || status === 'DONE' ? () => setStatus('DONE') : undefined}
        />
        <StatCard
          title="失败"
          value={totals.failed}
          suffix="个"
          valueStyle={totals.failed > 0 ? { color: 'var(--danger)' } : undefined}
          onClick={totals.failed > 0 || status === 'FAILED' ? () => setStatus('FAILED') : undefined}
        />
      </div>

      {items.length === 0 && !page.loading ? (
        <Card>
          <EmptyState
            filtered={hasFilter}
            onClearFilters={clearFilters}
            description="还没有工作流——新建一个把模板串起来"
          />
        </Card>
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {items.map((workflow) => (
            <Card
              key={workflow.id}
              size="small"
              hoverable
              className="app-card"
              onClick={() => navigate(`/workflows/${workflow.id}`)}
            >
              <div className="workflow-card">
                <div className="workflow-card__main">
                  <Typography.Text strong>{workflow.name ?? '未命名工作流'}</Typography.Text>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {projectName.get(workflow.project_id) ?? '—'} · 定义 v
                    {workflow.definition_version ?? 1} ·{' '}
                    {workflow.created_at
                      ? new Date(workflow.created_at).toLocaleString('zh-CN')
                      : '—'}
                  </Typography.Text>
                  <Space size={4} wrap>
                    <Tag>{workflow.steps?.length ?? 0} 步</Tag>
                    {/* **步骤状态用中文**——枚举值用户得自己翻译 */}
                    {Object.entries(workflow.status_distribution ?? {}).map(([stepStatus, count]) => (
                      <Tag key={stepStatus} color={stepStatusMeta(stepStatus).color}>
                        {stepStatusMeta(stepStatus).label} {count}
                      </Tag>
                    ))}
                  </Space>
                </div>
                <div className="workflow-card__progress">
                  <Progress
                    percent={progressOf(workflow)}
                    size="small"
                    status={workflow.status === 'FAILED' ? 'exception' : undefined}
                  />
                  <StatusTag status={workflow.status} kind="workflow" />
                </div>
              </div>
            </Card>
          ))}
          <LoadMore
            hasMore={page.hasMore}
            loading={page.loadingMore}
            count={items.length}
            unit="次"
            onLoadMore={page.loadMore}
          />
        </Space>
      )}
    </Page>
  )
}
