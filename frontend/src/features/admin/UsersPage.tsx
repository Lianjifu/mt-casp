/**
 * 用户管理。
 *
 * **用户是全局身份，租户内的身份由 Membership 表达**——
 * 所以这里管两件事：这个人是谁（邮箱、显示名、平台管理员标记），
 * 以及他在哪些租户里、是什么角色。
 *
 * **租户身份用整组替换而不是追加**——前端给的是"最终的成员身份列表"，
 * 后端据此对齐。多一个"撤销某人的某租户身份"的行内操作太琐碎，
 * 在编辑弹窗里改列表更省事。
 *
 * **删除是真删**——用户行下面挂着作业、审计、用量等历史记录，
 * 那些记录引用的是用户 ID；所以后端连同成员身份一起删，
 * 历史记录本身保留（审计里的 actor 置空）。
 */

import { DeleteOutlined, EditOutlined, KeyOutlined, PlusOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import {
  useCreateUser,
  useDeleteUser,
  useResetUserPassword,
  useTenants,
  useUpdateUser,
} from '@/api/admin'
import type { Schemas } from '@/api/client'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface UserForm {
  email: string
  display_name: string
  password?: string
  status?: string
  is_platform_admin?: boolean
  /** 租户身份——数组里每一项是"一个租户 + 一个角色" */
  memberships: { tenant_id: string; role: string }[]
}

const ROLE_OPTIONS = [
  { value: 'TENANT_ADMIN', label: '租户管理员' },
  { value: 'RESEARCHER', label: '科研人员' },
  { value: 'AUDITOR', label: '审计员' },
]

const ROLE_LABEL: Record<string, string> = {
  TENANT_ADMIN: '租户管理员',
  RESEARCHER: '科研人员',
  AUDITOR: '审计员',
}

export function UsersPage() {
  const { message } = App.useApp()
  const [keyword, setKeyword] = useState('')
  const [tenantId, setTenantId] = useState<string | undefined>()
  const [editing, setEditing] = useState<Schemas['UserResponse'] | null>(null)
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<UserForm>()
  const tenants = useTenants()
  const create = useCreateUser()
  const update = useUpdateUser()
  const remove = useDeleteUser()
  const resetPassword = useResetUserPassword()

  const page = useCursorPage<Schemas['UserResponse']>('/api/v1/admin/users', {
    query: { q: keyword.trim() || undefined, tenant_id: tenantId },
    limit: 50,
  })
  const items = page.items

  const stats = {
    total: items.length,
    admins: items.filter((item) => item.is_platform_admin).length,
    suspended: items.filter((item) => item.status !== 'ACTIVE').length,
  }

  function openCreate() {
    setEditing(null)
    form.resetFields()
    form.setFieldsValue({ memberships: [] })
    setOpen(true)
  }

  function openEdit(record: Schemas['UserResponse']) {
    setEditing(record)
    form.resetFields()
    form.setFieldsValue({
      email: record.email,
      display_name: record.display_name,
      status: record.status,
      is_platform_admin: record.is_platform_admin,
      memberships: (record.memberships ?? []).map((item) => ({
        tenant_id: item.tenant_id,
        role: item.role,
      })),
    })
    setOpen(true)
  }

  async function handleSubmit() {
    const values = await form.validateFields()
    const memberships = (values.memberships ?? []).map((item) => ({
      tenant_id: item.tenant_id,
      role: item.role as 'TENANT_ADMIN' | 'RESEARCHER' | 'AUDITOR',
    }))
    try {
      if (editing) {
        await update.mutateAsync({
          userId: editing.id,
          payload: {
            display_name: values.display_name,
            status: values.status,
            is_platform_admin: values.is_platform_admin,
            memberships,
          },
        })
        message.success('用户已更新')
      } else {
        await create.mutateAsync({
          email: values.email,
          display_name: values.display_name,
          password: values.password ?? '',
          is_platform_admin: values.is_platform_admin ?? false,
          memberships,
        })
        message.success('用户已创建')
      }
      // **列表要重新拉**——``useCursorPage`` 自己管数据，不走 react-query 的缓存，
      // mutation 里失效的那个 key 它看不见。
      page.reset()
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '保存失败')
    }
  }

  async function handleResetPassword(record: Schemas['UserResponse']) {
    let value = ''
    Modal.confirm({
      title: `重置 ${record.email} 的密码`,
      content: (
        <Input.Password
          placeholder="新密码（至少 8 位）"
          style={{ marginTop: 12 }}
          onChange={(event) => {
            value = event.target.value
          }}
        />
      ),
      okText: '重置',
      cancelText: '取消',
      onOk: async () => {
        if (value.length < 8) {
          message.error('密码至少 8 位')
          throw new Error('密码太短')
        }
        try {
          await resetPassword.mutateAsync({ userId: record.id, password: value })
          page.reset()
          message.success('密码已重置')
        } catch (error) {
          message.error(error instanceof Error ? error.message : '重置失败')
          throw error
        }
      },
    })
  }

  async function handleDelete(record: Schemas['UserResponse']) {
    try {
      await remove.mutateAsync(record.id)
      page.reset()
      message.success('用户已删除')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '删除失败')
    }
  }

  const columns: ColumnsType<Schemas['UserResponse']> = [
    {
      title: '用户',
      dataIndex: 'email',
      key: 'email',
      render: (value: string, record) => (
        <div>
          <div style={{ fontWeight: 550 }}>{record.display_name}</div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {value}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: '租户身份',
      key: 'memberships',
      render: (_, record) =>
        (record.memberships ?? []).length > 0 ? (
          <Space size={[6, 6]} wrap>
            {(record.memberships ?? []).map((item) => (
              <Tag key={item.tenant_id} color="blue">
                {item.tenant_name} · {ROLE_LABEL[item.role] ?? item.role}
              </Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            未加入任何租户
          </Typography.Text>
        ),
    },
    {
      title: '平台管理员',
      dataIndex: 'is_platform_admin',
      key: 'is_platform_admin',
      width: 110,
      render: (value: boolean) =>
        value ? <Tag color="gold">是</Tag> : <Tag>否</Tag>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'green' : 'default'}>
          {value === 'ACTIVE' ? '启用' : '停用'}
        </Tag>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 170,
      render: (_, record) => (
        <Space size={4}>
          <Tooltip title="编辑">
            <Button
              type="text"
              aria-label="编辑用户"
              icon={<EditOutlined />}
              onClick={() => openEdit(record)}
            />
          </Tooltip>
          <Tooltip title="重置密码">
            <Button
              type="text"
              aria-label="重置密码"
              icon={<KeyOutlined />}
              onClick={() => void handleResetPassword(record)}
            />
          </Tooltip>
          <Popconfirm
            title="删除用户"
            description={`确定删除 ${record.email}？该用户的租户身份会一并移除。`}
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => void handleDelete(record)}
          >
            <Button type="text" danger aria-label="删除用户" icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

  const hasFilter = Boolean(keyword.trim()) || Boolean(tenantId)

  return (
    <Page
      title="用户管理"
      description="平台级的用户目录；用户在租户里的角色在这里一并维护。"
      actions={
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
          新建用户
        </Button>
      }
      filters={
        <>
          <Input
            placeholder="邮箱或姓名"
            allowClear
            style={{ width: 220 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <Select
            allowClear
            placeholder="全部租户"
            style={{ minWidth: 180 }}
            value={tenantId}
            onChange={setTenantId}
            options={(tenants.data ?? []).map((tenant) => ({
              value: tenant.id,
              label: tenant.name,
            }))}
          />
          {hasFilter ? (
            <Button
              type="link"
              onClick={() => {
                setKeyword('')
                setTenantId(undefined)
              }}
            >
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
          gap: 16,
          marginBottom: 16,
        }}
      >
        <StatCard title="用户" value={stats.total} suffix="人" />
        <StatCard title="平台管理员" value={stats.admins} suffix="人" />
        <StatCard title="已停用" value={stats.suspended} suffix="人" />
      </div>

      <Table
        className="app-table"
        rowKey="id"
        loading={page.loading}
        columns={columns}
        dataSource={items}
        pagination={false}
        locale={{
          emptyText: (
            <EmptyState
              filtered={hasFilter}
              onClearFilters={() => {
                setKeyword('')
                setTenantId(undefined)
              }}
              description={hasFilter ? '没有符合条件的用户' : '还没有用户'}
            />
          ),
        }}
      />

      <LoadMore
        hasMore={page.hasMore}
        loading={page.loadingMore}
        count={items.length}
        onLoadMore={page.loadMore}
      />

      <Modal
        open={open}
        title={editing ? '编辑用户' : '新建用户'}
        onCancel={() => setOpen(false)}
        onOk={() => void handleSubmit()}
        confirmLoading={create.isPending || update.isPending}
        okText={editing ? '保存' : '创建'}
        cancelText="取消"
        width={560}
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item
            name="email"
            label="邮箱"
            rules={[
              { required: true, message: '请输入邮箱' },
              { type: 'email', message: '邮箱格式不对' },
            ]}
            extra={editing ? '邮箱是登录凭据，创建后不可改' : undefined}
          >
            <Input placeholder="例如：zhang@example.com" disabled={Boolean(editing)} />
          </Form.Item>

          <Form.Item
            name="display_name"
            label="显示名"
            rules={[{ required: true, message: '请输入显示名' }]}
          >
            <Input placeholder="例如：张三" />
          </Form.Item>

          {editing ? null : (
            <Form.Item
              name="password"
              label="初始密码"
              rules={[{ required: true, message: '请输入初始密码' }]}
            >
              <Input.Password placeholder="至少 8 位" />
            </Form.Item>
          )}

          <Space size={24} wrap>
            <Form.Item name="is_platform_admin" label="平台管理员" valuePropName="checked">
              <Switch />
            </Form.Item>
            {editing ? (
              <Form.Item name="status" label="状态">
                <Select
                  style={{ width: 140 }}
                  options={[
                    { value: 'ACTIVE', label: '启用' },
                    { value: 'SUSPENDED', label: '停用' },
                  ]}
                />
              </Form.Item>
            ) : null}
          </Space>

          <Form.List name="memberships">
            {(fields, { add, remove }) => (
              <>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 8,
                  }}
                >
                  <Typography.Text strong style={{ fontSize: 13 }}>
                    租户身份
                  </Typography.Text>
                  <Button size="small" icon={<PlusOutlined />} onClick={() => add({ role: 'RESEARCHER' })}>
                    添加
                  </Button>
                </div>
                {fields.length === 0 ? (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    还没有分配租户身份——这个人登录后会看不到任何租户。
                  </Typography.Text>
                ) : null}
                {fields.map((field) => (
                  <Space key={field.key} align="baseline" style={{ display: 'flex' }}>
                    <Form.Item
                      name={[field.name, 'tenant_id']}
                      rules={[{ required: true, message: '请选择租户' }]}
                      style={{ flex: 1 }}
                    >
                      <Select
                        placeholder="选择租户"
                        options={(tenants.data ?? []).map((tenant) => ({
                          value: tenant.id,
                          label: tenant.name,
                        }))}
                      />
                    </Form.Item>
                    <Form.Item
                      name={[field.name, 'role']}
                      initialValue="RESEARCHER"
                      style={{ width: 140 }}
                    >
                      <Select options={ROLE_OPTIONS} />
                    </Form.Item>
                    <Button type="text" danger onClick={() => remove(field.name)}>
                      移除
                    </Button>
                  </Space>
                ))}
              </>
            )}
          </Form.List>
        </Form>
      </Modal>
    </Page>
  )
}
