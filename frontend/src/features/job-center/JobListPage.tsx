/**
 * 作业管理。
 *
 * **筛选与搜索都交给后端**——前端翻页翻不到第 51 条作业，
 * 名字搜索也一样，后端有才做。
 *
 * **列表用游标分页**——后端给的是不透明游标，不是页码，
 * 所以这里是"加载更多"而不是翻页器。
 *
 * **状态卡就是筛选器**——用户想看"哪些在跑""哪些要处理"，
 * 点一下卡片比去下拉框里翻状态列表快。
 *
 * **运行中的作业会自己走**——队列与运行时长每 10 秒重算，
 * 列表也在轮询，状态不会停在打开页面的那一刻。
 */

import { ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { Button, Card, Input, Select, Space, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { JobResponse } from '@/api/common'
import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { jobStatusMeta } from '@/constants/status'
import { useNow } from '@/hooks/useNow'
import { JOB_STATUSES, type JobStatus } from '@/types'
import { JobRowActions } from './JobRowActions'

/** 需要用户看一眼的状态——失败、被拒、等着重试。 */
const ATTENTION_STATUSES: JobStatus[] = ['FAILED', 'REJECTED', 'RETRY_WAIT']

/** 还在流程里的状态——这类作业会自己往前走，列表要轮询。 */
const ACTIVE_STATUSES: JobStatus[] = [
  'CREATED',
  'VALIDATING',
  'QUEUED',
  'DISPATCHING',
  'SUBMITTED',
  'RUNNING',
  'COLLECTING',
  'CANCELLING',
  'RETRY_WAIT',
]

function formatTime(value: string | null | undefined): string {
  if (!value) {
    return '—'
  }
  return new Date(value).toLocaleString('zh-CN')
}

/** 时长。**`now` 由页面每秒推进**——运行中的作业时长要自己走。 */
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

/** 资源规格——用户点作业之前先知道它要占多少。 */
function resourceChips(job: JobResponse): string[] {
  const request = job.resource_request ?? {}
  const chips: string[] = []
  const cpu = request['cpu_cores']
  if (typeof cpu === 'number' && cpu > 0) {
    chips.push(`${cpu} 核`)
  }
  const memory = request['mem_mb']
  if (typeof memory === 'number' && memory > 0) {
    chips.push(memory >= 1024 ? `${(memory / 1024).toFixed(1)} GB` : `${memory} MB`)
  }
  const gpu = request['gpu_count']
  if (typeof gpu === 'number' && gpu > 0) {
    chips.push(`${gpu} GPU`)
  }
  return chips
}

export function JobListPage() {
  const navigate = useNavigate()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [statuses, setStatuses] = useState<JobStatus[]>([])
  const [keyword, setKeyword] = useState('')
  // **搜索要按下回车或点按钮才生效**——每敲一个字就发一次请求没有意义
  const [search, setSearch] = useState('')

  const projects = useProjects()
  const now = useNow(10_000)
  /** 有没有还在流程里的作业——决定要不要轮询 */
  const [hasActive, setHasActive] = useState(false)

  const query = useMemo(
    () => ({
      project_id: projectId,
      status: statuses.length > 0 ? statuses : undefined,
      q: search || undefined,
    }),
    [projectId, statuses, search],
  )

  const page = useCursorPage<JobResponse>('/api/v1/jobs', {
    query,
    limit: 50,
    // **有活跃作业就勤快点**——5 秒；没有就放慢到 15 秒，
    // 但不停：别人新提交的作业也得看得见
    pollInterval: hasActive ? 5_000 : 15_000,
  })
  const items = page.items

  useEffect(() => {
    setHasActive(
      items.some((job) => ACTIVE_STATUSES.includes(job.status as JobStatus)),
    )
  }, [items])

  const projectName = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  const stats = useMemo(() => {
    const inProgress = items.filter((job) =>
      ACTIVE_STATUSES.includes(job.status as JobStatus),
    ).length
    const queued = items.filter((job) => job.status === 'QUEUED').length
    const attention = items.filter((job) =>
      ATTENTION_STATUSES.includes(job.status as JobStatus),
    ).length
    return { inProgress, queued, attention }
  }, [items])

  const columns: ColumnsType<JobResponse> = [
    {
      title: '作业',
      key: 'name',
      render: (_, record) => {
        const chips = resourceChips(record)
        return (
          <div className="job-cell">
            <div className="job-cell__title">
              <a onClick={() => navigate(`/jobs/${record.id}`)}>
                {record.name ?? record.id.slice(0, 8)}
              </a>
              <Typography.Text
                copyable={{ text: record.id }}
                className="job-cell__id"
              >
                {record.id.slice(0, 8)}
              </Typography.Text>
            </div>
            {chips.length > 0 ? (
              <div className="job-cell__chips">
                {chips.map((chip) => (
                  <Tag key={chip} bordered={false}>
                    {chip}
                  </Tag>
                ))}
              </div>
            ) : null}
            {record.error_message ? (
              <Tooltip title={record.error_message}>
                <div className="job-cell__error">{record.error_message}</div>
              </Tooltip>
            ) : null}
          </div>
        )
      },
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
      title: '排队',
      key: 'queued',
      width: 100,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">{formatDuration(record.queued_at, record.started_at, now)}</span>
      ),
    },
    {
      title: '运行',
      key: 'running',
      width: 100,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">
          {formatDuration(record.started_at, record.finished_at, now)}
        </span>
      ),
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
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (value: string) => formatTime(value),
    },
    {
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_, record) => <JobRowActions job={record} onDone={page.refresh} />,
    },
  ]

  const hasFilter = Boolean(projectId) || statuses.length > 0 || Boolean(search)

  function clearFilters() {
    setProjectId(undefined)
    setStatuses([])
    setKeyword('')
    setSearch('')
  }

  /** 点状态卡即筛选——**再点一次同一个就取消**。 */
  function toggleStatuses(next: JobStatus[]) {
    const same = next.every((status) => statuses.includes(status)) && statuses.length === next.length
    setStatuses(same ? [] : next)
  }

  /** 卡片是不是当前筛选——**零个的时候不再点它**，点了只会看到一张空表。 */
  function cardFilter(next: JobStatus[], count: number): (() => void) | undefined {
    const applied =
      next.length === statuses.length && next.every((status) => statuses.includes(status))
    if (count === 0 && !applied) {
      return undefined
    }
    return () => toggleStatuses(next)
  }

  return (
    <Page
      title="作业管理"
      description="按项目、状态与名称筛选；运行中的作业会自动刷新。"
      actions={
        <Space>
          <Button
            icon={<ReloadOutlined />}
            onClick={page.refresh}
            loading={page.refreshing}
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
            options={JOB_STATUSES.map((status) => ({
              value: status,
              label: jobStatusMeta(status).label,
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
          title="作业"
          value={items.length}
          suffix="个"
          hint="已加载"
          onClick={clearFilters}
        />
        <StatCard
          title="进行中"
          value={stats.inProgress}
          suffix="个"
          hint="排队 / 派发 / 运行 / 收集"
          valueStyle={stats.inProgress > 0 ? { color: 'var(--success)' } : undefined}
          onClick={cardFilter(ACTIVE_STATUSES, stats.inProgress)}
        />
        <StatCard
          title="排队中"
          value={stats.queued}
          suffix="个"
          valueStyle={stats.queued > 0 ? { color: 'var(--info)' } : undefined}
          onClick={cardFilter(['QUEUED'], stats.queued)}
        />
        <StatCard
          title="需要处理"
          value={stats.attention}
          suffix="个"
          valueStyle={stats.attention > 0 ? { color: 'var(--danger)' } : undefined}
          hint="失败 / 被拒 / 等待重试"
          onClick={cardFilter(ATTENTION_STATUSES, stats.attention)}
        />
      </div>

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
          rowClassName={(record) =>
            ATTENTION_STATUSES.includes(record.status as JobStatus) ? 'job-row--attention' : ''
          }
          onRow={(record) => ({
            onDoubleClick: () => navigate(`/jobs/${record.id}`),
            style: { cursor: 'default' },
          })}
        />
        <LoadMore
          hasMore={page.hasMore}
          loading={page.loadingMore}
          count={items.length}
          unit="个"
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
