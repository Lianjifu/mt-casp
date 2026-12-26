/**
 * 任务中心。
 *
 * **筛选只做后端支持的两种**：项目与状态。软件、集群、名称筛选后端接口不支持，
 * 不在这里做"看起来能用其实不生效"的筛选器。
 */

import { ReloadOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Card, Select, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { type JobResponse, queryKeys } from '@/api/common'
import { useJobs } from '@/api/jobs'
import { useProjects } from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { PageHeader } from '@/components/common/PageHeader'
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

  const projects = useProjects()
  const jobs = useJobs({ project_id: projectId, status: statuses.length > 0 ? statuses : undefined })

  const projectName = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  const columns: ColumnsType<JobResponse> = [
    {
      title: '任务名',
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
      render: (value: string) => projectName.get(value) ?? '—',
    },
    {
      title: '优先级',
      dataIndex: 'priority',
      key: 'priority',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '排队时长',
      key: 'queued',
      width: 110,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">{formatDuration(record.queued_at, record.started_at)}</span>
      ),
    },
    {
      title: '运行时长',
      key: 'running',
      width: 110,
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
  ]

  const hasFilter = Boolean(projectId) || statuses.length > 0

  return (
    <Card>
      <PageHeader
        title="任务中心"
        description="按项目与状态筛选；活跃任务会自动刷新。"
        extra={
          <Space>
            <Button
              icon={<ReloadOutlined />}
              onClick={() => void queryClient.invalidateQueries({ queryKey: queryKeys.jobs() })}
            >
              刷新
            </Button>
            <Button type="primary" onClick={() => navigate('/jobs/new')}>
              新建任务
            </Button>
          </Space>
        }
      />
      <Space wrap style={{ marginBottom: 16 }}>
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
          mode="multiple"
          placeholder="全部状态"
          style={{ minWidth: 260 }}
          value={statuses}
          onChange={(value: JobStatus[]) => setStatuses(value)}
          maxTagCount={3}
          options={JOB_STATUSES.map((status) => ({ value: status, label: status }))}
        />
        {hasFilter ? (
          <Button
            type="link"
            onClick={() => {
              setProjectId(undefined)
              setStatuses([])
            }}
          >
            清除筛选
          </Button>
        ) : null}
      </Space>

      <Table
        rowKey="id"
        size="middle"
        loading={jobs.isLoading}
        columns={columns}
        dataSource={jobs.data?.items ?? []}
        locale={{
          emptyText: (
            <EmptyState
              filtered={hasFilter}
              onClearFilters={() => {
                setProjectId(undefined)
                setStatuses([])
              }}
            />
          ),
        }}
        pagination={false}
      />
      {jobs.data?.next_cursor ? (
        <div style={{ textAlign: 'center', marginTop: 16 }}>
          <Tag color="blue">还有更多结果</Tag>
        </div>
      ) : null}
      {jobs.error ? (
        <div style={{ marginTop: 12, color: '#999' }}>
          列表加载失败：
          {jobs.error instanceof Error ? jobs.error.message : '未知错误'}
          <Button type="link" size="small" onClick={() => void jobs.refetch()}>
            重试
          </Button>
        </div>
      ) : null}
    </Card>
  )
}
