/** 审计日志：按动作与租户筛选，详情抽屉展示完整 JSON。 */

import { Card, Drawer, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { AuditLogResponse } from '@/api/common'
import { useAuditLogs, useTenants } from '@/api/admin'
import { PageHeader } from '@/components/common/PageHeader'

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
  const logs = useAuditLogs({ tenant_id: tenantId, action })

  const columns: ColumnsType<AuditLogResponse> = [
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 180, render: (v: string | null) => (v ? new Date(v).toLocaleString('zh-CN') : '—') },
    { title: '动作', dataIndex: 'action', key: 'action', width: 170, render: (v: string) => <Tag>{v}</Tag> },
    { title: '操作方', dataIndex: 'actor_type', key: 'actor_type', width: 100 },
    { title: '资源', dataIndex: 'resource_type', key: 'resource_type', width: 130 },
    { title: '资源 ID', dataIndex: 'resource_id', key: 'resource_id', render: (v: string | null) => (v ? v.slice(0, 12) : '—') },
    {
      title: '结果',
      dataIndex: 'result',
      key: 'result',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'ALLOW' ? 'green' : 'red'}>{value}</Tag>
      ),
    },
  ]

  return (
    <>
      <PageHeader title="审计日志" description="所有写操作与被拒绝的访问都在这里。" />
      <Card size="small">
        <Space style={{ marginBottom: 12 }} wrap>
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
        </Space>
        <Table
          size="small"
          rowKey="id"
          loading={logs.isLoading}
          columns={columns}
          dataSource={logs.data?.items ?? []}
          pagination={{ pageSize: 20 }}
          onRow={(record) => ({ onClick: () => setDetail(record), style: { cursor: 'pointer' } })}
        />
      </Card>
      <Drawer open={detail !== null} onClose={() => setDetail(null)} width={520}>
        <Typography.Title level={5}>{detail?.action}</Typography.Title>
        <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, fontSize: 12 }}>
          {JSON.stringify(detail?.detail ?? {}, null, 2)}
        </pre>
      </Drawer>
    </>
  )
}
