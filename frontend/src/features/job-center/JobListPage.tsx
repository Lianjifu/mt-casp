/**
 * 作业管理。
 *
 * **筛选与搜索都交给后端**——前端翻页翻不到第 51 条任务，
 * 名字搜索也一样，后端有才做。
 *
 * **列表用游标分页**——后端给的是不透明游标，不是页码，
 * 所以这里是"加载更多"而不是翻页器。
 */

import { ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Card, Col, Input, Row, Select, Space, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { type JobResponse, queryKeys } from '@/api/common'
import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { JOB_STATUSES, type JobStatus } from '@/types'

function formatTime(value: string | null | undefined): string {
  if (!value) {
    return '—'
  }
  return new Date(value).toLocaleString('zh-CN')
}

function formatDuration(from: string | null | undefined, to: string | null | undefined): string {
  if (!from) {
    return '—'
  }
  const start = new Date(from).getTime()
  const end = to ? new Date(to).getTime() : Date.now()
  const seconds = Math.max(0, Math.round((end - start) / 1000))
  if (seconds < 60) return `${seconds} 秒`
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`
  return `${(seconds / 3600).toFixed(1)} 小时`
}

export function JobListPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [statuses, setStatuses] = useState<JobStatus[]>([])
  const [keyword, setKeyword] = useState('')
  // **搜索要按下回车或点按钮才生效**——每敲一个字就发一次请求没有意义
  const [search, setSearch] = useState('')

  const projects = useProjects()

  const query = useMemo(
    () => ({
      project_id: projectId,
      status: statuses.length > 0 ? statuses : undefined,
      q: search || undefined,
    }),
    [projectId, statuses, search],
  )

  const page = useCursorPage<JobResponse>('/api/v1/jobs', { query, limit: 50 })
  const items = page.items

  const projectName = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  const stats = useMemo(() => {
    const running = items.filter((job) => job.status === 'RUNNING').length
    const queued = items.filter((job) => job.status === 'QUEUED').length
    const succeeded = items.filter((job) => job.status === 'SUCCEEDED').length
    const failed = items.filter((job) => job.status === 'FAILED').length
    return { running, queued, succeeded, failed }
  }, [items])

  const columns: ColumnsType<JobResponse> = [
    {
      title: '作业名',
      dataIndex: 'name',
      key: 'name',
      render: (value: string | null, record) => (
        <a onClick={() => navigate(`/jobs/${record.id}`)}>{value ?? record.id.slice(0, 8)}</a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => <StatusTag status={value} />,
    },
    {
      title: '项目',
      dataIndex: 'project_id',
      key: 'project_id',
      width: 140,
      render: (value: string) => projectName.get(value) ?? '—',
    },
    {
      title: '优先级',
      dataIndex: 'priority',
      key: 'priority',
      width: 80,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '排队',
      key: 'queued',
      width: 100,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">{formatDuration(record.queued_at, record.started_at)}</span>
      ),
    },
    {
      title: '运行',
      key: 'running',
      width: 100,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">{formatDuration(record.started_at, record.finished_at)}</span>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (value: string) => formatTime(value),
    },
    {
      title: 'ID',
      dataIndex: 'id',
      key: 'id',
      width: 110,
      render: (value: string) => (
        <Typography.Text copyable={{ text: value }} style={{ fontSize: 11 }}>
          {value.slice(0, 8)}
        </Typography.Text>
      ),
    },
  ]

  const hasFilter = Boolean(projectId) || statuses.length > 0 || Boolean(search)

  function clearFilters() {
    setProjectId(undefined)
    setStatuses([])
    setKeyword('')
    setSearch('')
  }

  return (
    <Page
      title="作业管理"
      description="按项目、状态与名称筛选；运行中的作业会自动刷新。"
      actions={
        <Space>
          <Button
            icon={<ReloadOutlined />}
            onClick={() => void queryClient.invalidateQueries({ queryKey: queryKeys.jobs() })}
          >
            刷新
          </Button>
          <Button type="primary" onClick={() => navigate('/jobs/new')}>
            新建作业
          </Button>
        </Space>
      }
      filters={
        <>
          <Input
            prefix={<SearchOutlined />}
            placeholder="作业名或作业 ID"
            allowClear
            style={{ width: 220 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            onPressEnter={() => setSearch(keyword.trim())}
          />
          <Button size="small" onClick={() => setSearch(keyword.trim())}>
            搜索
          </Button>
          <Select
            allowClear
            placeholder="全部项目"
            style={{ minWidth: 180 }}
            value={projectId}
            onChange={setProjectId}
            options={(projects.data?.items ?? []).map((project) => ({
              value: project.id,
              label: project.name,
            }))}
          />
          <Select
            allowClear
            mode="multiple"
            placeholder="全部状态"
            style={{ minWidth: 240 }}
            value={statuses}
            onChange={(value: JobStatus[]) => setStatuses(value)}
            maxTagCount={2}
            options={JOB_STATUSES.map((status) => ({ value: status, label: status }))}
          />
          {hasFilter ? (
            <Button type="link" onClick={clearFilters}>
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <StatCard title="已加载" value={items.length} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard title="运行中" value={stats.running} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard title="排队中" value={stats.queued} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard
            title="成功 / 失败"
            value={`${stats.succeeded} / ${stats.failed}`}
            hint="本页统计"
          />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          rowKey="id"
          size="middle"
          loading={page.loading}
          columns={columns}
          dataSource={items}
          locale={{
            emptyText: <EmptyState filtered={hasFilter} onClearFilters={clearFilters} />,
          }}
          pagination={false}
          onRow={(record) => ({
            onDoubleClick: () => navigate(`/jobs/${record.id}`),
            style: { cursor: 'default' },
          })}
        />
        <LoadMore
          hasMore={page.hasMore}
          loading={page.loadingMore}
          count={items.length}
          onLoadMore={page.loadMore}
        />
        {page.error ? (
          <Typography.Text type="danger" style={{ fontSize: 12 }}>
            加载失败：{page.error.message}
            <Button type="link" size="small" onClick={page.reset}>
              重试
            </Button>
          </Typography.Text>
        ) : null}
      </Card>
    </Page>
  )
}
