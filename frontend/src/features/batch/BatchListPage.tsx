/**
 * 批次列表。
 *
 * **批次不是新的一等资源**——它只是把一批同参数的作业分组管理，
 * 所以这里只展示汇总与入口。
 *
 * **列表用游标分页**——后端给的是不透明游标，客户端翻页翻不到第 51 个批次。
 */

import { PlusOutlined } from '@ant-design/icons'
import { Button, Card, Col, Row, Select, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { BatchResponse } from '@/api/common'
import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { useAuthStore } from '@/store/auth'
import { BATCH_STATUSES, type BatchStatus } from '@/types'

export function BatchListPage() {
  const navigate = useNavigate()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [status, setStatus] = useState<BatchStatus | undefined>()
  const projects = useProjects()
  const capabilities = useAuthStore((state) => state.capabilities)

  const query = useMemo(() => ({ project_id: projectId }), [projectId])
  const page = useCursorPage<BatchResponse>('/api/v1/batches', { query, limit: 50 })
  const items = page.items

  /** 状态筛选在前端做——批次状态是批次自身的属性，后端列表接口不接这个参数。 */
  const visible = useMemo(
    () => (status ? items.filter((batch) => batch.status === status) : items),
    [items, status],
  )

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
      title: '总数',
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
        capabilities.includes('batch.create') ? (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/batches/new')}>
            新建批次
          </Button>
        ) : null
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
              label: <StatusTag status={item} kind="batch" />,
            }))}
          />
          {hasFilter ? (
            <Button
              type="link"
              onClick={() => {
                setProjectId(undefined)
                setStatus(undefined)
              }}
            >
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="已加载批次" value={items.length} suffix="个" hint="统计范围为已加载的批次" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="运行中" value={stats.running} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="成功率"
            value={successRate ?? '—'}
            suffix={successRate !== null ? '%' : undefined}
            hint={stats.shards > 0 ? `${stats.succeeded}/${stats.shards} 个分片成功` : '暂无分片'}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="失败分片"
            value={stats.failed}
            suffix="个"
            valueStyle={{ color: 'var(--danger)' }}
          />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          rowKey="id"
          loading={page.loading}
          columns={columns}
          dataSource={visible}
          pagination={false}
          locale={{
            emptyText: (
              <EmptyState
                filtered={hasFilter}
                onClearFilters={() => {
                  setProjectId(undefined)
                  setStatus(undefined)
                }}
              />
            ),
          }}
        />
        <LoadMore
          hasMore={page.hasMore}
          loading={page.loadingMore}
          count={visible.length}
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
