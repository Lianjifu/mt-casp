/**
 * 批量计算列表。
 *
 * **批次不是新的一等资源**——它只是把一批同参数的作业分组管理，
 * 所以这里只展示汇总与入口。
 *
 * **列表用游标分页**——后端给的是不透明游标，客户端翻页翻不到第 51 个批次。
 *
 * **状态筛选交给后端**——前端筛只能筛已加载的那一页，
 * 批次多了以后会漏。
 *
 * **状态卡就是筛选器**——用户找的是"哪些还在跑""哪些失败了"。
 */

import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Progress, Select, Space, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { BatchResponse } from '@/api/common'
import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { batchStatusMeta } from '@/constants/status'
import { useAuthStore } from '@/store/auth'
import { BATCH_STATUSES, type BatchStatus } from '@/types'

/** 还在跑的批次——它们会自己往前走，列表要轮询。 */
const ACTIVE_STATUSES: BatchStatus[] = ['CREATING', 'RUNNING']

export function BatchListPage() {
  const navigate = useNavigate()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [status, setStatus] = useState<BatchStatus | undefined>()
  const projects = useProjects()
  const capabilities = useAuthStore((state) => state.capabilities)
  const [hasActive, setHasActive] = useState(false)

  const query = useMemo(
    () => ({ project_id: projectId, status }),
    [projectId, status],
  )
  const page = useCursorPage<BatchResponse>('/api/v1/batches', {
    query,
    limit: 50,
    // **有批次在跑就勤快点**——分片在后台生成，状态一直在变
    pollInterval: hasActive ? 5_000 : 15_000,
  })
  const items = page.items

  useEffect(() => {
    setHasActive(items.some((item) => ACTIVE_STATUSES.includes(item.status as BatchStatus)))
  }, [items])

  const stats = useMemo(() => {
    let running = 0
    let shards = 0
    let succeeded = 0
    let failed = 0
    for (const batch of items) {
      if (batch.status === 'RUNNING') {
        running += 1
      }
      shards += batch.total_count
      succeeded += batch.success_count
      failed += batch.failed_count
    }
    return { running, shards, succeeded, failed }
  }, [items])

  /** 成功率——分母是已加载批次的全部分片。 */
  const successRate = stats.shards > 0 ? Math.round((stats.succeeded / stats.shards) * 100) : null

  const hasFilter = Boolean(projectId) || Boolean(status)

  function clearFilters() {
    setProjectId(undefined)
    setStatus(undefined)
  }

  /** 批次进度——已结束的分片占总分的比例。 */
  function progressOf(batch: BatchResponse): number {
    if (batch.total_count <= 0) {
      return 0
    }
    return Math.round(((batch.success_count + batch.failed_count) / batch.total_count) * 100)
  }

  const columns: ColumnsType<BatchResponse> = [
    {
      title: '批次名',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => navigate(`/batches/${record.id}`)}>{value}</a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => <StatusTag status={value} kind="batch" />,
    },
    {
      title: '进度',
      key: 'progress',
      width: 160,
      render: (_, record) => {
        const percent = progressOf(record)
        return (
          <Progress
            percent={percent}
            size="small"
            status={record.failed_count > 0 ? 'exception' : undefined}
          />
        )
      },
    },
    {
      title: '分片',
      dataIndex: 'total_count',
      key: 'total_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '成功',
      dataIndex: 'success_count',
      key: 'success_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '失败',
      dataIndex: 'failed_count',
      key: 'failed_count',
      width: 90,
      align: 'right',
      render: (value: number) => (
        <span className="tabular" style={value > 0 ? { color: 'var(--danger)' } : undefined}>
          {value}
        </span>
      ),
    },
    {
      title: '并发上限',
      dataIndex: 'max_concurrency',
      key: 'max_concurrency',
      width: 100,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
  ]

  return (
    <Page
      title="批量计算"
      description="同一套模板跑多组参数；每个分片都是一个普通作业。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={page.refresh} loading={page.refreshing}>
            刷新
          </Button>
          {capabilities.includes('batch.create') ? (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/batches/new')}>
              新建批次
            </Button>
          ) : null}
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
            style={{ minWidth: 150 }}
            value={status}
            onChange={setStatus}
            options={BATCH_STATUSES.map((item) => ({
              value: item,
              label: batchStatusMeta(item).label,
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
          title="批次"
          value={items.length}
          suffix="个"
          hint="已加载"
          onClick={clearFilters}
        />
        <StatCard
          title="运行中"
          value={stats.running}
          suffix="个"
          valueStyle={stats.running > 0 ? { color: 'var(--info)' } : undefined}
          onClick={
            stats.running > 0 || status === 'RUNNING' ? () => setStatus('RUNNING') : undefined
          }
        />
        <StatCard
          title="成功率"
          value={successRate ?? '—'}
          suffix={successRate !== null ? '%' : undefined}
          hint={stats.shards > 0 ? `${stats.succeeded}/${stats.shards} 个分片成功` : '暂无分片'}
        />
        <StatCard
          title="失败分片"
          value={stats.failed}
          suffix="个"
          valueStyle={stats.failed > 0 ? { color: 'var(--danger)' } : undefined}
          hint="已加载批次合计"
          onClick={
            stats.failed > 0 || status === 'FAILED' ? () => setStatus('FAILED') : undefined
          }
        />
      </div>

      <Card size="small" className="app-card">
        <Table
          rowKey="id"
          loading={page.loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{
            emptyText: <EmptyState filtered={hasFilter} onClearFilters={clearFilters} />,
          }}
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
