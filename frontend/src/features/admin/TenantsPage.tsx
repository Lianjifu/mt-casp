/**
 * 租户管理。
 *
 * **平台级的开户入口**——租户内的成员与配额在各自页面维护，
 * 这里只管租户本身与它的状态。
 *
 * **角色列只显示当前账号在该租户里的身份**——后端没有"列出某个租户的全部成员"
 * 的接口，不能拿一个接口的数据冒充另一个接口的。
 */

import { PlusOutlined } from '@ant-design/icons'
import { App, Button, Form, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useCreateTenant, useTenants } from '@/api/admin'
import type { Schemas } from '@/api/client'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { useAuthStore } from '@/store/auth'

interface CreateForm {
  slug: string
  name: string
}

const ROLE_LABEL: Record<string, string> = {
  TENANT_ADMIN: '租户管理员',
  RESEARCHER: '科研人员',
  AUDITOR: '审计员',
}

export function TenantsPage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<CreateForm>()
  const [keyword, setKeyword] = useState('')
  const [status, setStatus] = useState<string | undefined>()
  const tenants = useTenants()
  const create = useCreateTenant()
  // 当前账号在各个租户里的身份——只有这些租户才有角色
  const memberships = useAuthStore((state) => state.tenants)

  const items = useMemo(() => tenants.data ?? [], [tenants.data])

  const roleMap = useMemo(() => {
    const map = new Map<string, string>()
    for (const tenant of memberships) {
      map.set(tenant.id, tenant.role)
    }
    return map
  }, [memberships])

  const stats = useMemo(() => {
    const active = items.filter((tenant) => tenant.status === 'ACTIVE').length
    return { active, suspended: items.length - active }
  }, [items])

  // 租户列表一次性返回全部（没有分页），所以筛选在前端做
  const filtered = useMemo(() => {
    const needle = keyword.trim().toLowerCase()
    return items.filter((tenant) => {
      if (status && tenant.status !== status) {
        return false
      }
      if (!needle) {
        return true
      }
      return (
        tenant.name.toLowerCase().includes(needle) ||
        tenant.slug.toLowerCase().includes(needle)
      )
    })
  }, [items, keyword, status])

  const hasFilter = Boolean(keyword.trim()) || Boolean(status)

  const columns: ColumnsType<Schemas['TenantResponse']> = [
    {
      title: '租户',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={(event) => {
          event.stopPropagation()
          navigate(`/admin/tenants/${record.id}`)
        }}>
          {value}
        </a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 160,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'green' : 'default'}>
          {value === 'ACTIVE' ? '启用' : '停用'}
        </Tag>
      ),
    },
    {
      title: '本账号角色',
      key: 'role',
      width: 130,
      render: (_, record) => {
        const role = roleMap.get(record.id)
        return role ? (
          <Tag color={role === 'TENANT_ADMIN' ? 'blue' : 'default'}>
            {ROLE_LABEL[role] ?? role}
          </Tag>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            非成员
          </Typography.Text>
        )
      },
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

  function clearFilters() {
    setKeyword('')
    setStatus(undefined)
  }

  return (
    <Page
      title="租户管理"
      description="平台级的租户开户入口；租户内的成员与配额在租户详情里维护。"
      actions={
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
          新建租户
        </Button>
      }
      filters={
        <>
          <Input
            placeholder="名称或标识"
            allowClear
            style={{ width: 220 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <Select
            allowClear
            placeholder="全部状态"
            style={{ minWidth: 140 }}
            value={status}
            onChange={setStatus}
            options={[
              { value: 'ACTIVE', label: '启用' },
              { value: 'SUSPENDED', label: '停用' },
            ]}
          />
          {hasFilter ? (
            <Button type="link" onClick={clearFilters}>
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 16, marginBottom: 16 }}>
        <StatCard title="租户" value={items.length} suffix="个" />
        <StatCard title="启用中" value={stats.active} suffix="个" />
        <StatCard
          title="停用"
          value={stats.suspended}
          suffix="个"
          valueStyle={stats.suspended > 0 ? { color: 'var(--warning)' } : undefined}
        />
      </div>

      <Table
        className="app-table"
        rowKey="id"
        loading={tenants.isLoading}
        columns={columns}
        dataSource={filtered}
        pagination={false}
        locale={{
          emptyText: (
            <EmptyState
              filtered={hasFilter}
              onClearFilters={clearFilters}
              description={hasFilter ? '没有符合条件的租户' : '还没有租户'}
            />
          ),
        }}
        onRow={(record) => ({
          className: 'clickable-row',
          onClick: () => navigate(`/admin/tenants/${record.id}`),
        })}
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
    </Page>
  )
}
