/**
 * 成员与邀请。
 *
 * **以前把人加进来只能手填用户 UUID**——用户得先去别处找到自己的 ID，
 * 再抄进表单；抄错了还查不出原因。这里换成两段：
 * 成员目录（挑人）+ 邀请（发出去了有状态可查）。
 *
 * **邀请按邮箱发**——被邀请的人可能还没有账号。
 * 接受之后身份一次到位：先是租户成员，再按作用域进组。
 *
 * **这一页只管人，不管权限规则**——角色到能力的映射在
 * 「权限管理」里看，那是后端策略，不是在页面上点两下的事。
 */

import { MailOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Form,
  Input,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import {
  useAcceptInvitation,
  useCreateInvitation,
  useReceivedInvitations,
  useRevokeInvitation,
  useTenantInvitations,
  useTenantUsers,
} from '@/api/members'
import { useGroups } from '@/api/groups'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface InviteForm {
  email: string
  scope_type: 'TENANT' | 'GROUP'
  scope_id?: string
  role: 'LEADER' | 'MEMBER'
  tenant_role: 'TENANT_ADMIN' | 'RESEARCHER' | 'AUDITOR'
  message?: string
}

/** 租户角色中文名。 */
const TENANT_ROLE_LABEL: Record<string, string> = {
  TENANT_ADMIN: '租户管理员',
  RESEARCHER: '研究者',
  AUDITOR: '审计员',
}

const SCOPE_LABEL: Record<string, string> = {
  TENANT: '本租户',
  GROUP: '课题组',
}

const STATUS_LABEL: Record<string, string> = {
  PENDING: '待接受',
  ACCEPTED: '已接受',
  REVOKED: '已撤销',
}

export function MembersPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const users = useTenantUsers()
  const groups = useGroups()
  const invitations = useTenantInvitations()
  const received = useReceivedInvitations()
  const create = useCreateInvitation()
  const accept = useAcceptInvitation()
  const revoke = useRevokeInvitation()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<InviteForm>()
  const scopeType = Form.useWatch('scope_type', form)

  const pending = (invitations.data ?? []).filter((item) => item.status === 'PENDING')
  const stats = useMemo(() => {
    const list = users.data ?? []
    return {
      total: list.length,
      admins: list.filter((user) => user.tenant_role === 'TENANT_ADMIN').length,
      pending: pending.length,
    }
  }, [users.data, pending.length])

  async function handleCreate() {
    const values = await form.validateFields()
    try {
      await create.mutateAsync({
        email: values.email,
        scope_type: values.scope_type,
        scope_id: values.scope_type === 'GROUP' ? values.scope_id : undefined,
        role: values.role,
        tenant_role: values.tenant_role,
        message: values.message,
      })
      message.success('邀请已发出')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '发邀请失败')
    }
  }

  async function handleAccept(invitationId: string) {
    try {
      await accept.mutateAsync(invitationId)
      message.success('已加入')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '接受失败')
    }
  }

  async function handleRevoke(invitationId: string) {
    try {
      await revoke.mutateAsync(invitationId)
      message.success('邀请已撤销')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '撤销失败')
    }
  }

  const userColumns: ColumnsType<NonNullable<ReturnType<typeof useTenantUsers>['data']>[number]> = [
    { title: '姓名', dataIndex: 'display_name', key: 'display_name' },
    { title: '邮箱', dataIndex: 'email', key: 'email' },
    {
      title: '租户角色',
      dataIndex: 'tenant_role',
      key: 'tenant_role',
      width: 140,
      render: (value: string) => (
        <Tag color={value === 'TENANT_ADMIN' ? 'blue' : 'default'}>
          {TENANT_ROLE_LABEL[value] ?? value}
        </Tag>
      ),
    },
  ]

  const inviteColumns: ColumnsType<NonNullable<ReturnType<typeof useTenantInvitations>['data']>[number]> = [
    { title: '邮箱', dataIndex: 'email', key: 'email' },
    {
      title: '加到哪儿',
      dataIndex: 'scope_type',
      key: 'scope_type',
      width: 160,
      render: (value: string, record) => (
        <span>
          {SCOPE_LABEL[value] ?? value}
          {record.scope_name ? ` · ${record.scope_name}` : ''}
        </span>
      ),
    },
    {
      title: '组内角色',
      dataIndex: 'role',
      key: 'role',
      width: 100,
      render: (value: string, record) =>
        record.scope_type === 'GROUP' ? (value === 'LEADER' ? '组长' : '组员') : '—',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'PENDING' ? 'processing' : value === 'ACCEPTED' ? 'success' : 'default'}>
          {STATUS_LABEL[value] ?? value}
        </Tag>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 90,
      render: (_, record) =>
        record.status === 'PENDING' ? (
          <Popconfirm
            title="撤销这份邀请？"
            okText="撤销"
            cancelText="取消"
            onConfirm={() => void handleRevoke(record.id)}
          >
            <Button type="link" size="small" danger>
              撤销
            </Button>
          </Popconfirm>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            —
          </Typography.Text>
        ),
    },
  ]

  return (
    <Page
      title="成员与邀请"
      description="成员目录与成员邀请——加人进组、进项目从这里发起。"
      actions={
        <Space>
          <Button
            icon={<ReloadOutlined />}
            onClick={() => {
              void users.refetch()
              void invitations.refetch()
              void received.refetch()
            }}
          >
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            发邀请
          </Button>
        </Space>
      }
    >
      {(received.data ?? []).length > 0 ? (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="有邀请等着你接受"
          description={
            <Space direction="vertical" size={4} style={{ width: '100%' }}>
              {(received.data ?? []).map((item) => (
                <div key={item.id} className="row-between">
                  <span>
                    {item.scope_name ? `${item.scope_name}` : '本租户'} · {item.tenant_role}
                    {item.message ? ` · ${item.message}` : ''}
                  </span>
                  <Button size="small" type="primary" onClick={() => void handleAccept(item.id)}>
                    接受
                  </Button>
                </div>
              ))}
            </Space>
          }
        />
      ) : null}

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={8}>
          <StatCard title="租户成员" value={stats.total} suffix="人" />
        </Col>
        <Col xs={12} lg={8}>
          <StatCard title="租户管理员" value={stats.admins} suffix="人" />
        </Col>
        <Col xs={12} lg={8}>
          <StatCard title="待接受邀请" value={stats.pending} suffix="份" />
        </Col>
      </Row>

      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Card
          title="成员目录"
          size="small"
          className="app-card"
          extra={
            <a onClick={() => navigate('/admin/permissions')}>去权限管理调整角色</a>
          }
        >
          <Table
            size="small"
            className="app-table"
            rowKey="id"
            loading={users.isLoading}
            columns={userColumns}
            dataSource={users.data ?? []}
            pagination={false}
            locale={{ emptyText: <EmptyState description="本租户还没有成员" /> }}
          />
        </Card>

        <Card title="邀请" size="small" className="app-card">
          <Table
            size="small"
            className="app-table"
            rowKey="id"
            loading={invitations.isLoading}
            columns={inviteColumns}
            dataSource={invitations.data ?? []}
            pagination={false}
            locale={{ emptyText: <EmptyState description="还没有发出过邀请" /> }}
          />
        </Card>
      </Space>

      <Modal
        open={open}
        title="发邀请"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={create.isPending}
        okText="发出"
        cancelText="取消"
      >
        <Form
          form={form}
          layout="vertical"
          style={{ marginTop: 16 }}
          initialValues={{ scope_type: 'TENANT', role: 'MEMBER', tenant_role: 'RESEARCHER' }}
        >
          <Form.Item
            name="email"
            label="邮箱"
            rules={[{ required: true, type: 'email', message: '请填写有效邮箱' }]}
            extra="对方用这个邮箱登录后就能接受邀请"
          >
            <Input prefix={<MailOutlined />} placeholder="name@example.com" />
          </Form.Item>
          <Form.Item name="scope_type" label="加到哪儿">
            <Select
              options={[
                { value: 'TENANT', label: '本租户' },
                { value: 'GROUP', label: '某个课题组' },
              ]}
            />
          </Form.Item>
          {scopeType === 'GROUP' ? (
            <Form.Item name="scope_id" label="课题组" rules={[{ required: true, message: '请选择课题组' }]}>
              <Select
                showSearch
                optionFilterProp="label"
                placeholder="选择课题组"
                options={(groups.data?.items ?? []).map((group) => ({
                  value: group.id,
                  label: group.name,
                }))}
              />
            </Form.Item>
          ) : null}
          {scopeType === 'GROUP' ? (
            <Form.Item name="role" label="组内角色">
              <Select
                options={[
                  { value: 'MEMBER', label: '组员' },
                  { value: 'LEADER', label: '组长' },
                ]}
              />
            </Form.Item>
          ) : null}
          <Form.Item name="tenant_role" label="租户角色">
            <Select
              options={[
                { value: 'RESEARCHER', label: '研究者' },
                { value: 'AUDITOR', label: '审计员' },
                { value: 'TENANT_ADMIN', label: '租户管理员' },
              ]}
            />
          </Form.Item>
          <Form.Item name="message" label="留言">
            <Input.TextArea rows={2} maxLength={200} showCount />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
