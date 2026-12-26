/** 租户详情：基本信息、状态、数据授权。 */

import { App, Button, Card, Descriptions, Form, Input, Modal, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'
import { useParams } from 'react-router-dom'

import { grantDataAccess, useTenant } from '@/api/admin'
import { PageHeader } from '@/components/common/PageHeader'

interface GrantForm {
  admin_user_id: string
  scope: string
}

export function TenantDetailPage() {
  const { tenantId = '' } = useParams()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<GrantForm>()
  const tenant = useTenant(tenantId)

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
      })
      message.success('已授予数据访问权')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '授权失败')
    }
  }

  if (!tenant.data) {
    return <PageHeader title="租户详情" description="加载中或不存在。" />
  }

  const record = tenant.data

  return (
    <>
      <PageHeader
        title={record.name}
        description={`标识 ${record.slug}`}
        extra={
          <Button type="primary" onClick={() => setOpen(true)}>
            授予数据访问权
          </Button>
        }
      />
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Card size="small" title="基本信息">
          <Descriptions size="small" column={2} bordered>
            <Descriptions.Item label="标识">{record.slug}</Descriptions.Item>
            <Descriptions.Item label="状态">
              <Tag color={record.status === 'ACTIVE' ? 'green' : 'default'}>{record.status}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="创建时间">
              {record.created_at ? new Date(record.created_at).toLocaleString('zh-CN') : '—'}
            </Descriptions.Item>
            <Descriptions.Item label="ID">
              <code>{record.id}</code>
            </Descriptions.Item>
          </Descriptions>
        </Card>
        <Card size="small" title="平台管理员数据授权">
          <TypographyHint />
          <Table
            size="small"
            rowKey="admin_user_id"
            columns={columns}
            dataSource={[]}
            pagination={false}
            locale={{ emptyText: '后端只提供授权接口，没有授权列表接口' }}
          />
        </Card>
      </Space>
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
            <Input placeholder="例如：科研数据" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

function TypographyHint() {
  return (
    <p style={{ color: '#999', fontSize: 12, marginTop: 0 }}>
      平台管理员访问科研数据需要独立授权，并带有效期；过期自动失效。
    </p>
  )
}
