/** 租户管理。 */

import { PlusOutlined } from '@ant-design/icons'
import { App, Button, Card, Form, Input, Modal, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { Schemas } from '@/api/client'
import { useCreateTenant, useTenants } from '@/api/admin'
import { PageHeader } from '@/components/common/PageHeader'

interface CreateForm {
  slug: string
  name: string
}

export function TenantsPage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<CreateForm>()
  const tenants = useTenants()
  const create = useCreateTenant()

  const columns: ColumnsType<Schemas['TenantResponse']> = [
    {
      title: '租户',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => navigate(`/admin/tenants/${record.id}`)}>{value}</a>
      ),
    },
    { title: '标识', dataIndex: 'slug', key: 'slug', width: 160, render: (v: string) => <Tag>{v}</Tag> },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'green' : 'default'}>{value}</Tag>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (value: string | null) => (value ? new Date(value).toLocaleString('zh-CN') : '—'),
    },
  ]

  async function handleCreate() {
    const values = await form.validateFields()
    try {
      await create.mutateAsync(values)
      message.success('租户已创建')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  return (
    <Card>
      <PageHeader
        title="租户管理"
        description="平台级的租户开户入口；租户内的成员与配额在租户详情里维护。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建租户
          </Button>
        }
      />
      <Table
        rowKey="id"
        loading={tenants.isLoading}
        columns={columns}
        dataSource={tenants.data ?? []}
        pagination={false}
      />
      <Modal
        open={open}
        title="新建租户"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={create.isPending}
        okText="创建"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: '请输入名称' }]}>
            <Input placeholder="例如：材料实验室" />
          </Form.Item>
          <Form.Item
            name="slug"
            label="标识"
            rules={[{ required: true, message: '请输入标识' }]}
            extra="全局唯一，创建后不可改"
          >
            <Input placeholder="例如：mats-lab" />
          </Form.Item>
        </Form>
        <Space />
      </Modal>
    </Card>
  )
}
