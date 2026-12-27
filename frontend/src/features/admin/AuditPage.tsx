/**
 * 审计日志。
 *
 * **列表用游标分页**——后端给的是不透明游标，不是页码，
 * 所以这里是"加载更多"而不是翻页器；翻页器只会让人翻不到第 51 条。
 *
 * **没有搜索框**——后端只支持按租户与动作筛选，
 * 做个假的关键词搜索只会让人以为搜过了。
 */

import { ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Col, Descriptions, Drawer, Row, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'

import { useTenants } from '@/api/admin'
import type { AuditLogResponse } from '@/api/common'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

const ACTIONS = [
  'JOB_SUBMIT',
  'JOB_CANCEL',
  'JOB_RETRY',
  'FILE_DOWNLOAD',
  'FILE_UPLOAD',
  'QUOTA_UPDATE',
  'TEMPLATE_PUBLISH',
  'TENANT_CREATE',
  'TENANT_UPDATE',
  'ADMIN_DATA_GRANT',
  'ADMIN_DATA_ACCESS',
  'BATCH_CREATE',
  'BATCH_CANCEL',
  'WORKFLOW_CREATE',
  'USAGE_VOID',
]

export function AuditPage() {
  const [tenantId, setTenantId] = useState<string | undefined>()
  const [action, setAction] = useState<string | undefined>()
  const [detail, setDetail] = useState<AuditLogResponse | null>(null)
  const tenants = useTenants()

  const query = useMemo(
    () => ({ tenant_id: tenantId, action }),
    [tenantId, action],
  )
  const page = useCursorPage<AuditLogResponse>('/api/v1/admin/audit-logs', {
    query,
    limit: 50,
  })
  const items = page.items

  const stats = useMemo(() => {
    const denied = items.filter((item) => item.result !== 'ALLOW').length
    const actors = new Set(items.map((item) => item.actor_user_id ?? item.actor_type)).size
    return { denied, actors }
  }, [items])

  const tenantName = useMemo(() => {
    const map = new Map<string, string>()
    for (const tenant of tenants.data ?? []) {
      map.set(tenant.id, tenant.name)
    }
    return map
  }, [tenants.data])

  const hasFilter = Boolean(tenantId) || Boolean(action)

  const columns: ColumnsType<AuditLogResponse> = [
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 175,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
    {
      title: '动作',
      dataIndex: 'action',
      key: 'action',
      width: 175,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '操作方',
      dataIndex: 'actor_type',
      key: 'actor_type',
      width: 130,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <span style={{ fontSize: 13 }}>{value}</span>
          {record.actor_user_id ? (
            <Typography.Text copyable={{ text: record.actor_user_id }} style={{ fontSize: 11 }}>
              {record.actor_user_id.slice(0, 8)}
            </Typography.Text>
          ) : null}
        </Space>
      ),
    },
    {
      title: '资源',
      dataIndex: 'resource_type',
      key: 'resource_type',
      width: 150,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <span style={{ fontSize: 13 }}>{value}</span>
          {record.resource_id ? (
            <Typography.Text copyable={{ text: record.resource_id }} style={{ fontSize: 11 }}>
              {record.resource_id.slice(0, 12)}
            </Typography.Text>
          ) : null}
        </Space>
      ),
    },
    {
      title: '租户',
      dataIndex: 'tenant_id',
      key: 'tenant_id',
      width: 130,
      render: (value: string | null) => (value ? (tenantName.get(value) ?? value.slice(0, 8)) : '—'),
    },
    {
      title: '结果',
      dataIndex: 'result',
      key: 'result',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'ALLOW' ? 'green' : 'red'}>
          {value === 'ALLOW' ? '允许' : '拒绝'}
        </Tag>
      ),
    },
  ]

  function clearFilters() {
    setTenantId(undefined)
    setAction(undefined)
  }

  return (
    <Page
      title="审计日志"
      description="所有写操作与被拒绝的访问都在这里。"
      actions={
        <Button icon={<ReloadOutlined />} onClick={page.reset}>
          刷新
        </Button>
      }
      filters={
        <>
          <Select
            allowClear
            placeholder="全部租户"
            style={{ minWidth: 200 }}
            value={tenantId}
            onChange={setTenantId}
            options={(tenants.data ?? []).map((tenant) => ({ value: tenant.id, label: tenant.name }))}
          />
          <Select
            allowClear
            placeholder="全部动作"
            style={{ minWidth: 220 }}
            value={action}
            onChange={setAction}
            options={ACTIONS.map((item) => ({ value: item, label: item }))}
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
        <Col xs={12} lg={6}>
          <StatCard title="已加载" value={items.length} suffix="条" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="被拒绝"
            value={stats.denied}
            suffix="条"
            valueStyle={stats.denied > 0 ? { color: 'var(--danger)' } : undefined}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="操作方" value={stats.actors} suffix="个" hint="本页去重" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="筛选结果"
            value={hasFilter ? '筛选中' : '全部'}
            hint={hasFilter ? '按租户与动作过滤' : '未设置筛选条件'}
          />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          className="app-table"
          size="middle"
          rowKey="id"
          loading={page.loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{
            emptyText: (
              <EmptyState
                filtered={hasFilter}
                onClearFilters={clearFilters}
                description={hasFilter ? '没有符合筛选条件的记录' : '还没有审计记录'}
              />
            ),
          }}
          onRow={(record) => ({
            className: 'clickable-row',
            onClick: () => setDetail(record),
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

      <Drawer open={detail !== null} onClose={() => setDetail(null)} width={560}>
        {detail ? (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Space size={6} wrap>
              <Tag color={detail.result === 'ALLOW' ? 'green' : 'red'}>
                {detail.result === 'ALLOW' ? '允许' : '拒绝'}
              </Tag>
              <Tag>{detail.action}</Tag>
              <Tag>{detail.actor_type}</Tag>
            </Space>
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="时间">
                {detail.created_at ? new Date(detail.created_at).toLocaleString('zh-CN') : '—'}
              </Descriptions.Item>
              <Descriptions.Item label="操作方">
                {detail.actor_user_id ?? detail.actor_type}
              </Descriptions.Item>
              <Descriptions.Item label="资源类型">{detail.resource_type}</Descriptions.Item>
              <Descriptions.Item label="资源 ID">{detail.resource_id ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="租户">
                {detail.tenant_id
                  ? (tenantName.get(detail.tenant_id) ?? detail.tenant_id)
                  : '—'}
              </Descriptions.Item>
              <Descriptions.Item label="来源 IP">{detail.ip ?? '—'}</Descriptions.Item>
            </Descriptions>
            <div>
              <div className="section-label" style={{ marginBottom: 8 }}>
                详情
              </div>
              <pre
                style={{
                  background: 'var(--surface-sunken)',
                  padding: 12,
                  borderRadius: 8,
                  fontSize: 12,
                  margin: 0,
                  maxHeight: 360,
                  overflow: 'auto',
                }}
              >
                {JSON.stringify(detail.detail ?? {}, null, 2)}
              </pre>
            </div>
          </Space>
        ) : null}
      </Drawer>
    </Page>
  )
}
