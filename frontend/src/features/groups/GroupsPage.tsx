/**
 * 课题组管理。
 *
 * **课题组是授权维度，不是数据边界**——跨组共享要显式授权到项目。
 *
 * **成员与项目数来自详情接口**——列表接口不填这两个字段，
 * 只在详情里才算，所以这里按需把每个组的详情拉一遍。
 * 租户内的课题组数量不大，这个代价换来的数字是真的。
 *
 * **详情放抽屉里**——列表是"看全貌"的，抽屉是"钻进去"的，
 * 两者不该抢同一块屏幕。
 */

import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  Drawer,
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

import type { Schemas } from '@/api/client'
import {
  addGroupMember,
  fetchGroup,
  removeGroupMember,
  useCreateGroup,
  useDeleteGroup,
  useGroupMembers,
  useUpdateGroup,
} from '@/api/groups'
import { useQuery } from '@tanstack/react-query'
import { useCursorPage } from '@/api/useCursorPage'
import { useUserNames } from '@/api/members'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { UserSelect } from '@/components/common/UserSelect'

interface CreateForm {
  name: string
  slug?: string
  leader_user_id?: string
}

interface MemberForm {
  user_id: string
  role: 'LEADER' | 'MEMBER'
}

interface EditForm {
  name: string
  status: 'ACTIVE' | 'DISSOLVED'
}

/** 组内角色只有这两种取值——写死比让用户猜合法值可靠。 */
const ROLE_OPTIONS = [
  { value: 'LEADER', label: '组长' },
  { value: 'MEMBER', label: '组员' },
]

export function GroupsPage() {
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<CreateForm>()
  const [memberForm] = Form.useForm<MemberForm>()
  const create = useCreateGroup()
  const update = useUpdateGroup()
  const remove = useDeleteGroup()
  const [detailId, setDetailId] = useState<string | undefined>()
  const [editId, setEditId] = useState<string | undefined>()
  const [editForm] = Form.useForm<EditForm>()
  const members = useGroupMembers(detailId)

  const page = useCursorPage<Schemas['GroupResponse']>('/api/v1/groups', { limit: 50 })
  const items = page.items

  // 列表接口不返回成员数与项目数——详情里才算，所以这里补一遍
  const details = useQuery({
    queryKey: ['group-details', items.map((group) => group.id).join(',')],
    queryFn: async () => {
      const entries = await Promise.all(
        items.map(async (group) => [group.id, await fetchGroup(group.id)] as const),
      )
      return Object.fromEntries(entries)
    },
    enabled: items.length > 0,
    staleTime: 30_000,
  })

  const detailMap = useMemo(() => details.data ?? {}, [details.data])
  const userNames = useUserNames()

  const stats = useMemo(() => {
    const members = Object.values(detailMap).reduce((sum, group) => sum + group.member_count, 0)
    const projects = Object.values(detailMap).reduce((sum, group) => sum + group.project_count, 0)
    const leaders = Object.values(detailMap).filter((group) => group.leader_user_id).length
    return { members, projects, leaders }
  }, [detailMap])

  const detail = detailId ? detailMap[detailId] : undefined

  const columns: ColumnsType<Schemas['GroupResponse']> = [
    {
      title: '课题组',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a
          onClick={(event) => {
            event.stopPropagation()
            setDetailId(record.id)
          }}
        >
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
      title: '组长',
      dataIndex: 'leader_user_id',
      key: 'leader_user_id',
      width: 140,
      render: (value: string | null | undefined, record) => {
        const leader = detailMap[record.id]?.leader_user_id ?? value
        if (!leader) {
          return (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              未指定
            </Typography.Text>
          )
        }
        // **摆姓名，不摆 UUID**——一串十六进制谁也认不出来
        const name = userNames.get(leader)?.display_name
        return name ? (
          <Typography.Text style={{ fontSize: 12 }}>{name}</Typography.Text>
        ) : (
          <Typography.Text copyable={{ text: leader }} style={{ fontSize: 12 }}>
            {leader.slice(0, 8)}
          </Typography.Text>
        )
      },
    },
    {
      title: '组员',
      dataIndex: 'member_count',
      key: 'member_count',
      width: 90,
      align: 'right',
      render: (_value: number, record) => (
        <span className="tabular">{detailMap[record.id]?.member_count ?? '—'}</span>
      ),
    },
    {
      title: '项目',
      dataIndex: 'project_count',
      key: 'project_count',
      width: 90,
      align: 'right',
      render: (_value: number, record) => (
        <span className="tabular">{detailMap[record.id]?.project_count ?? '—'}</span>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 175,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'success' : 'default'}>
          {value === 'ACTIVE' ? '正常' : '已解散'}
        </Tag>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 140,
      render: (_, record) => (
        <Space size={0}>
          <Button
            type="link"
            size="small"
            onClick={(event) => {
              event.stopPropagation()
              editForm.setFieldsValue({ name: record.name, status: 'ACTIVE' })
              setEditId(record.id)
            }}
          >
            编辑
          </Button>
          <Popconfirm
            title="解散这个课题组？"
            description="组员与跨组共享会一并清除。"
            okText="解散"
            cancelText="取消"
            onConfirm={(event) => {
              event?.stopPropagation()
              void handleDelete(record.id)
            }}
          >
            <Button
              type="link"
              size="small"
              danger
              onClick={(event) => event.stopPropagation()}
            >
              解散
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  async function handleCreate() {
    const values = await form.validateFields()
    try {
      await create.mutateAsync(values)
      message.success('课题组已创建')
      setOpen(false)
      form.resetFields()
      page.reset()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  async function handleUpdate() {
    if (!editId) {
      return
    }
    const values = await editForm.validateFields()
    try {
      await update.mutateAsync({ groupId: editId, payload: values })
      message.success('课题组已更新')
      setEditId(undefined)
      page.reset()
      void details.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '更新失败')
    }
  }

  async function handleDelete(groupId: string) {
    try {
      await remove.mutateAsync(groupId)
      message.success('课题组已解散')
      page.reset()
      void details.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '解散失败')
    }
  }

  async function handleAddMember() {
    if (!detailId) {
      return
    }
    const values = await memberForm.validateFields()
    try {
      await addGroupMember(detailId, { user_id: values.user_id, role: values.role })
      message.success('成员已添加')
      memberForm.resetFields()
      await members.refetch()
      void details.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '添加成员失败')
    }
  }

  async function handleRemoveMember(userId: string) {
    if (!detailId) {
      return
    }
    try {
      await removeGroupMember(detailId, userId)
      message.success('成员已移除')
      await members.refetch()
      void details.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '移除成员失败')
    }
  }

  return (
    <Page
      title="课题组"
      description="课题组是授权维度，不是数据边界——跨组共享要显式授权到项目。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={page.reset}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建课题组
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="课题组" value={items.length} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="组员" value={stats.members} suffix="人" hint="已加载的课题组合计" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="关联项目" value={stats.projects} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="已指定组长" value={stats.leaders} suffix="个" />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          className="app-table"
          rowKey="id"
          loading={page.loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{ emptyText: <EmptyState description="还没有课题组" /> }}
          onRow={(record) => ({
            className: 'clickable-row',
            onClick: () => setDetailId(record.id),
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

      <Drawer
        open={Boolean(detailId)}
        onClose={() => setDetailId(undefined)}
        width={560}
        title={detail ? `${detail.name} · 组员` : '组员'}
        extra={
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            组员 {detail?.member_count ?? '—'} 人 · 项目 {detail?.project_count ?? '—'} 个
          </Typography.Text>
        }
      >
        {detailId ? (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Table
              size="small"
              className="app-table"
              rowKey="user_id"
              loading={members.isLoading}
              columns={[
                {
                  title: '成员',
                  dataIndex: 'user_id',
                  key: 'user_id',
                  render: (value: string) => (
                    <Typography.Text copyable={{ text: value }} style={{ fontSize: 12 }}>
                      {value.slice(0, 12)}
                    </Typography.Text>
                  ),
                },
                {
                  title: '角色',
                  dataIndex: 'role',
                  key: 'role',
                  width: 100,
                  render: (value: string) => (
                    <Tag color={value === 'LEADER' ? 'blue' : 'default'}>
                      {value === 'LEADER' ? '组长' : '组员'}
                    </Tag>
                  ),
                },
                {
                  title: '操作',
                  key: 'actions',
                  width: 90,
                  render: (_, record) => (
                    <Button
                      type="link"
                      size="small"
                      danger
                      onClick={() => void handleRemoveMember(record.user_id)}
                    >
                      移除
                    </Button>
                  ),
                },
              ]}
              dataSource={members.data ?? []}
              pagination={false}
              locale={{ emptyText: '还没有组员' }}
            />
            <Card size="small" className="app-card" title="添加成员">
              <Form
                form={memberForm}
                layout="vertical"
                initialValues={{ role: 'MEMBER' }}
              >
                <Form.Item
                  name="user_id"
                  label="成员"
                  rules={[{ required: true, message: '请选择成员' }]}
                >
                  <UserSelect
                    exclude={(members.data ?? []).map((member) => member.user_id)}
                    onChange={(userId) => memberForm.setFieldValue('user_id', userId)}
                  />
                </Form.Item>
                <Form.Item name="role" label="角色" rules={[{ required: true }]}>
                  <Select options={ROLE_OPTIONS} />
                </Form.Item>
                <Button type="primary" onClick={() => void handleAddMember()}>
                  添加成员
                </Button>
              </Form>
            </Card>
          </Space>
        ) : null}
      </Drawer>

      <Modal
        open={Boolean(editId)}
        title="编辑课题组"
        onCancel={() => setEditId(undefined)}
        onOk={() => void handleUpdate()}
        confirmLoading={update.isPending}
        okText="保存"
        cancelText="取消"
      >
        <Form form={editForm} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="status" label="状态">
            <Select
              options={[
                { value: 'ACTIVE', label: '正常' },
                { value: 'DISSOLVED', label: '已解散' },
              ]}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        open={open}
        title="新建课题组"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={create.isPending}
        okText="创建"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="slug" label="标识" extra="留空由平台生成">
            <Input placeholder="只允许小写字母、数字与连字符" />
          </Form.Item>
          <Form.Item name="leader_user_id" label="组长">
            <UserSelect
              placeholder="选择组长（可留空）"
              onChange={(userId) => form.setFieldValue('leader_user_id', userId)}
            />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
