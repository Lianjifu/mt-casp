/**
 * 租户详情。
 *
 * **基本信息、平台管理员数据授权、配额摘要**——
 * 三件事各占一块，配额只做摘要并链到配额管理页去改，
 * 免得同一个配额在两处编辑。
 *
 * **状态可以在这里改**——租户停用是最常见的运维动作，
 * 不该要求管理员先去列表页找行。
 */

import { ArrowLeftOutlined, LinkOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, DatePicker, Descriptions, Form, Input, Modal, Row, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { grantDataAccess, updateTenant, useAdminQuota, useTenant } from '@/api/admin'
import { Page } from '@/components/common/Page'
import { useAuthStore } from '@/store/auth'

interface GrantForm {
  admin_user_id: string
  scope: string
  expires_at?: Dayjs | null
}

const ROLE_LABEL: Record<string, string> = {
  TENANT_ADMIN: '租户管理员',
  RESEARCHER: '科研人员',
  AUDITOR: '审计员',
}

export function TenantDetailPage() {
  const { tenantId = '' } = useParams()
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<GrantForm>()
  const [saving, setSaving] = useState(false)
  const tenant = useTenant(tenantId)
  const quota = useAdminQuota(tenantId)
  const memberships = useAuthStore((state) => state.tenants)

  const record = tenant.data
  const role = memberships.find((item) => item.id === tenantId)?.role

  const columns: ColumnsType<{ admin_user_id: string; scope: string; expires_at: string | null }> = [
    {
      title: '管理员',
      dataIndex: 'admin_user_id',
      key: 'admin_user_id',
      render: (value: string) => <code>{value.slice(0, 8)}</code>,
    },
    { title: '授权范围', dataIndex: 'scope', key: 'scope' },
    {
      title: '有效期至',
      dataIndex: 'expires_at',
      key: 'expires_at',
      render: (value: string | null) => (value ? new Date(value).toLocaleString('zh-CN') : '长期有效'),
    },
  ]

  async function handleGrant() {
    const values = await form.validateFields()
    try {
      await grantDataAccess(values.admin_user_id, {
        tenant_id: tenantId,
        scope: values.scope,
        expires_at: values.expires_at ? values.expires_at.toISOString() : null,
      })
      message.success('已授予数据访问权')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '授权失败')
    }
  }

  async function handleToggleStatus() {
    if (!record) {
      return
    }
    const next = record.status === 'ACTIVE' ? 'SUSPENDED' : 'ACTIVE'
    setSaving(true)
    try {
      await updateTenant(tenantId, { status: next })
      message.success(next === 'ACTIVE' ? '租户已启用' : '租户已停用')
      await tenant.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '状态更新失败')
    } finally {
      setSaving(false)
    }
  }

  if (!record) {
    return (
      <Page title="租户详情" description="加载中或不存在。">
        <Card loading />
      </Page>
    )
  }

  const q = quota.data

  return (
    <Page
      title={
        <Space size={8}>
          <Button
            type="text"
            size="small"
            icon={<ArrowLeftOutlined />}
            onClick={() => navigate('/admin/tenants')}
          />
          {record.name}
          <Tag color={record.status === 'ACTIVE' ? 'green' : 'default'}>
            {record.status === 'ACTIVE' ? '启用' : '停用'}
          </Tag>
        </Space>
      }
      description={`标识 ${record.slug}`}
      actions={
        <Space>
          <Button
            danger={record.status === 'ACTIVE'}
            loading={saving}
            onClick={() => void handleToggleStatus()}
          >
            {record.status === 'ACTIVE' ? '停用租户' : '启用租户'}
          </Button>
          <Button type="primary" onClick={() => setOpen(true)}>
            授予数据访问权
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card size="small" className="app-card" title="基本信息">
            <Descriptions size="small" column={1}>
              <Descriptions.Item label="标识">{record.slug}</Descriptions.Item>
              <Descriptions.Item label="名称">{record.name}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={record.status === 'ACTIVE' ? 'green' : 'default'}>
                  {record.status === 'ACTIVE' ? '启用' : '停用'}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="本账号角色">
                {role ? (
                  <Tag color={role === 'TENANT_ADMIN' ? 'blue' : 'default'}>
                    {ROLE_LABEL[role] ?? role}
                  </Tag>
                ) : (
                  <Typography.Text type="secondary">非成员</Typography.Text>
                )}
              </Descriptions.Item>
              <Descriptions.Item label="创建时间">
                {record.created_at ? new Date(record.created_at).toLocaleString('zh-CN') : '—'}
              </Descriptions.Item>
              <Descriptions.Item label="ID">
                <Typography.Text copyable={{ text: record.id }} style={{ fontSize: 12 }}>
                  {record.id}
                </Typography.Text>
              </Descriptions.Item>
            </Descriptions>
          </Card>
        </Col>

        <Col xs={24} lg={12}>
          <Card
            size="small"
            className="app-card"
            title="配额摘要"
            extra={
              <Link to={`/admin/quotas?tenant=${record.id}`}>
                <Space size={4}>
                  <LinkOutlined />
                  去配额管理
                </Space>
              </Link>
            }
          >
            {quota.isLoading ? (
              <Typography.Text type="secondary">加载中…</Typography.Text>
            ) : !q ? (
              <Typography.Text type="secondary">
                该租户尚未配置配额——默认并发上限 10，其余维度不限。
              </Typography.Text>
            ) : (
              <Descriptions size="small" column={2}>
                <Descriptions.Item label="并发作业数">
                  <span className="tabular">{q.max_concurrent_jobs || '不限'}</span>
                </Descriptions.Item>
                <Descriptions.Item label="CPU 核数">
                  <span className="tabular">{q.max_cpu_cores || '不限'}</span>
                </Descriptions.Item>
                <Descriptions.Item label="GPU 卡数">
                  <span className="tabular">{q.max_gpu_count || '不限'}</span>
                </Descriptions.Item>
                <Descriptions.Item label="内存 (MB)">
                  <span className="tabular">{q.max_mem_mb || '不限'}</span>
                </Descriptions.Item>
                <Descriptions.Item label="存储 (MB)">
                  <span className="tabular">{q.max_storage_mb || '不限'}</span>
                </Descriptions.Item>
                <Descriptions.Item label="周期核时">
                  <span className="tabular">{q.max_core_hours_period || '不限'}</span>
                </Descriptions.Item>
                <Descriptions.Item label="配额周期" span={2}>
                  {q.period_start || q.period_end
                    ? `${q.period_start ?? '不限'} ~ ${q.period_end ?? '不限'}`
                    : '不限周期'}
                </Descriptions.Item>
              </Descriptions>
            )}
          </Card>
        </Col>
      </Row>

      <Card size="small" className="app-card" title="平台管理员数据授权" style={{ marginTop: 16 }}>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          平台管理员访问科研数据需要独立授权，并带有效期；过期自动失效。
          后端只提供授权接口，没有授权列表接口，所以这里看不到历史授权记录。
        </Typography.Paragraph>
        <Table
          size="small"
          rowKey="admin_user_id"
          columns={columns}
          dataSource={[]}
          pagination={false}
          locale={{ emptyText: '没有可展示的授权记录' }}
        />
      </Card>

      <Modal
        open={open}
        title="授予数据访问权"
        onCancel={() => setOpen(false)}
        onOk={() => void handleGrant()}
        okText="授予"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="admin_user_id" label="管理员用户 ID" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="scope" label="授权范围" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'READ', label: 'READ · 只读' },
                { value: 'WRITE', label: 'WRITE · 可写' },
              ]}
            />
          </Form.Item>
          <Form.Item
            name="expires_at"
            label="有效期至"
            extra="留空表示长期有效——过期自动失效"
          >
            <DatePicker showTime style={{ width: '100%' }} />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
