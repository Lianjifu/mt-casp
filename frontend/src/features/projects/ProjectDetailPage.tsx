/**
 * 项目详情：基本信息、成员、跨组共享。
 *
 * **成员与共享是项目这一层的权限边界**——成员决定谁能进项目，
 * 跨组共享决定哪个课题组能"看见"这个项目；两者都只授到项目粒度，
 * 不授任务、不授文件。
 */

import { EditOutlined, TeamOutlined, ShareAltOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Form,
  Input,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import type { JobResponse } from '@/api/common'
import type { Schemas } from '@/api/client'
import { useGroups } from '@/api/groups'
import { useCursorPage } from '@/api/useCursorPage'
import {
  useAddProjectMember,
  useProject,
  useProjectMembers,
  useProjectShares,
  useRemoveProjectMember,
  useRevokeProjectShare,
  useShareProject,
  useUpdateProject,
} from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { useAuthStore } from '@/store/auth'
import { PROJECT_ROLES } from '@/types'

interface EditForm {
  name: string
  description?: string
  version: number
}

const ROLE_LABEL: Record<string, string> = {
  PROJECT_ADMIN: '项目管理员',
  RESEARCHER: '研究者',
  VIEWER: '只读',
}

const PERMISSIONS = [
  { value: 'READ', label: '只读' },
  { value: 'WRITE', label: '可写' },
]

function formatTime(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString('zh-CN') : '—'
}

export function ProjectDetailPage() {
  const { projectId = '' } = useParams()
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<EditForm>()
  const project = useProject(projectId)
  const update = useUpdateProject(projectId)
  const members = useProjectMembers(projectId)
  const shares = useProjectShares(projectId)
  const capabilities = useAuthStore((state) => state.capabilities)

  const canManageMembers = capabilities.includes('project.manage_members')
  const canManageShares =
    capabilities.includes('project.write') || capabilities.includes('group.manage')

  const memberItems = useMemo(() => members.data ?? [], [members.data])
  const shareItems = useMemo(() => shares.data ?? [], [shares.data])

  if (!project.data) {
    return (
      <Page title="项目详情" description="加载中或没有访问权限。">
        <Card loading />
      </Page>
    )
  }

  const record = project.data

  async function handleSave() {
    const values = await form.validateFields()
    try {
      await update.mutateAsync({
        version: record.version,
        name: values.name,
        description: values.description,
      })
      message.success('已保存')
      setOpen(false)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '保存失败')
    }
  }

  return (
    <Page
      title={record.name}
      description={record.description ?? '项目详情'}
      actions={
        <Space>
          <Button onClick={() => navigate('/jobs')}>作业管理</Button>
          <Button
            icon={<EditOutlined />}
            onClick={() => {
              form.setFieldsValue({
                name: record.name,
                description: record.description ?? undefined,
                version: record.version,
              })
              setOpen(true)
            }}
          >
            编辑
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="成员" value={memberItems.length} suffix="人" icon={<TeamOutlined />} />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="跨组共享"
            value={shareItems.length}
            suffix="个课题组"
            icon={<ShareAltOutlined />}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="状态" value={record.status} hint={`版本 v${record.version}`} />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="创建时间" value={formatTime(record.created_at)} />
        </Col>
      </Row>

      <Tabs
        items={[
          {
            key: 'basic',
            label: '基本信息',
            children: (
              <Card size="small" className="app-card">
                <Descriptions size="small" column={3} bordered>
                  <Descriptions.Item label="标识">
                    <Typography.Text code>{record.slug}</Typography.Text>
                  </Descriptions.Item>
                  <Descriptions.Item label="状态">
                    <Tag color={record.status === 'ACTIVE' ? 'green' : 'default'}>
                      {record.status}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label="版本">{record.version}</Descriptions.Item>
                  <Descriptions.Item label="拥有者">
                    <Typography.Text code>
                      {record.owner_user_id ? record.owner_user_id.slice(0, 8) : '—'}
                    </Typography.Text>
                  </Descriptions.Item>
                  <Descriptions.Item label="所属课题组">
                    {record.group_id ? record.group_id.slice(0, 8) : '—'}
                  </Descriptions.Item>
                  <Descriptions.Item label="创建时间">
                    {formatTime(record.created_at)}
                  </Descriptions.Item>
                  <Descriptions.Item label="描述" span={3}>
                    {record.description ?? '—'}
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            ),
          },
          {
            key: 'members',
            label: `成员 (${memberItems.length})`,
            children: <MembersTab projectId={record.id} canManage={canManageMembers} />,
          },
          {
            key: 'shares',
            label: `共享访问 (${shareItems.length})`,
            children: <SharesTab projectId={record.id} canManage={canManageShares} />,
          },
          {
            key: 'jobs',
            label: '项目作业',
            children: <JobsTab projectId={record.id} />,
          },
        ]}
      />

      <Modal
        open={open}
        title="编辑项目"
        onCancel={() => setOpen(false)}
        onOk={() => void handleSave()}
        confirmLoading={update.isPending}
        okText="保存"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="项目名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="version" hidden>
            <Input />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}

/** 成员页签：加人与移除。 */
function MembersTab({ projectId, canManage }: { projectId: string; canManage: boolean }) {
  const { message } = App.useApp()
  const members = useProjectMembers(projectId)
  const addMember = useAddProjectMember(projectId)
  const removeMember = useRemoveProjectMember(projectId)
  const [userId, setUserId] = useState('')
  const [role, setRole] = useState<string>('RESEARCHER')

  const items = members.data ?? []

  const columns: ColumnsType<Schemas['ProjectMemberResponse']> = [
    {
      title: '用户 ID',
      dataIndex: 'user_id',
      key: 'user_id',
      render: (value: string) => (
        <Typography.Text copyable={{ text: value }} style={{ fontSize: 12 }}>
          {value.slice(0, 8)}
        </Typography.Text>
      ),
    },
    {
      title: '角色',
      dataIndex: 'role',
      key: 'role',
      width: 140,
      render: (value: string) => <Tag color="blue">{ROLE_LABEL[value] ?? value}</Tag>,
    },
    {
      title: '操作',
      key: 'actions',
      width: 100,
      render: (_, row) =>
        canManage ? (
          <Popconfirm
            title="移除该成员？"
            okText="移除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() =>
              removeMember.mutate(row.user_id, {
                onSuccess: () => message.success('已移除成员'),
                onError: (error) =>
                  message.error(error instanceof Error ? error.message : '移除失败'),
              })
            }
          >
            <Button type="link" size="small" danger>
              移除
            </Button>
          </Popconfirm>
        ) : null,
    },
  ]

  return (
    <Card size="small" className="app-card">
      {canManage ? (
        <Space wrap style={{ marginBottom: 12 }}>
          <Input
            placeholder="用户 ID（UUID）"
            style={{ width: 300 }}
            value={userId}
            onChange={(event) => setUserId(event.target.value)}
          />
          <Select
            value={role}
            style={{ width: 150 }}
            onChange={setRole}
            options={PROJECT_ROLES.map((item) => ({ value: item, label: ROLE_LABEL[item] }))}
          />
          <Button
            type="primary"
            disabled={!userId.trim()}
            loading={addMember.isPending}
            onClick={() =>
              addMember.mutate(
                { user_id: userId.trim(), role },
                {
                  onSuccess: () => {
                    message.success('已添加成员')
                    setUserId('')
                  },
                  onError: (error) =>
                    message.error(error instanceof Error ? error.message : '添加失败'),
                },
              )
            }
          >
            添加成员
          </Button>
        </Space>
      ) : null}
      <Table
        size="small"
        rowKey="user_id"
        loading={members.isLoading}
        columns={columns}
        dataSource={items}
        pagination={false}
        locale={{ emptyText: <EmptyState description="还没有成员" /> }}
      />
    </Card>
  )
}

/** 共享页签：授权给别的课题组与撤销。 */
function SharesTab({ projectId, canManage }: { projectId: string; canManage: boolean }) {
  const { message } = App.useApp()
  const shares = useProjectShares(projectId)
  const groups = useGroups()
  const share = useShareProject(projectId)
  const revoke = useRevokeProjectShare(projectId)
  const [groupId, setGroupId] = useState<string | undefined>()
  const [permission, setPermission] = useState<string>('READ')

  const items = shares.data ?? []
  const groupName = useMemo(() => {
    const map = new Map<string, string>()
    for (const group of groups.data?.items ?? []) {
      map.set(group.id, group.name)
    }
    return map
  }, [groups.data])

  const columns: ColumnsType<Schemas['ProjectShareResponse']> = [
    {
      title: '课题组',
      dataIndex: 'group_id',
      key: 'group_id',
      render: (value: string) => groupName.get(value) ?? value.slice(0, 8),
    },
    {
      title: '权限',
      dataIndex: 'permission',
      key: 'permission',
      width: 110,
      render: (value: string) => (
        <Tag color={value === 'WRITE' ? 'orange' : 'blue'}>
          {value === 'WRITE' ? '可写' : '只读'}
        </Tag>
      ),
    },
    {
      title: '授权人',
      dataIndex: 'granted_by',
      key: 'granted_by',
      width: 120,
      render: (value: string | null | undefined) =>
        value ? value.slice(0, 8) : '—',
    },
    {
      title: '操作',
      key: 'actions',
      width: 100,
      render: (_, row) =>
        canManage ? (
          <Popconfirm
            title="撤销共享？"
            okText="撤销"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() =>
              revoke.mutate(row.group_id, {
                onSuccess: () => message.success('已撤销共享'),
                onError: (error) =>
                  message.error(error instanceof Error ? error.message : '撤销失败'),
              })
            }
          >
            <Button type="link" size="small" danger>
              撤销
            </Button>
          </Popconfirm>
        ) : null,
    },
  ]

  return (
    <Card size="small" className="app-card">
      {canManage ? (
        <Space wrap style={{ marginBottom: 12 }}>
          <Select
            showSearch
            placeholder="选择课题组"
            style={{ minWidth: 220 }}
            value={groupId}
            onChange={setGroupId}
            options={(groups.data?.items ?? []).map((group) => ({
              value: group.id,
              label: group.name,
            }))}
          />
          <Select
            value={permission}
            style={{ width: 120 }}
            onChange={setPermission}
            options={PERMISSIONS}
          />
          <Button
            type="primary"
            disabled={!groupId}
            loading={share.isPending}
            onClick={() =>
              share.mutate(
                { group_id: groupId as string, permission },
                {
                  onSuccess: () => {
                    message.success('已授权')
                    setGroupId(undefined)
                  },
                  onError: (error) =>
                    message.error(error instanceof Error ? error.message : '授权失败'),
                },
              )
            }
          >
            授权
          </Button>
        </Space>
      ) : null}
      <Table
        size="small"
        rowKey="group_id"
        loading={shares.isLoading}
        columns={columns}
        dataSource={items}
        pagination={false}
        locale={{ emptyText: <EmptyState description="还没有跨组共享" /> }}
      />
    </Card>
  )
}

/**
 * 项目下的作业。
 *
 * **列表用游标分页**——后端给的是不透明游标，
 * 所以这里是"加载更多"而不是翻页器。
 */
function JobsTab({ projectId }: { projectId: string }) {
  const navigate = useNavigate()
  const page = useCursorPage<JobResponse>('/api/v1/jobs', {
    query: { project_id: projectId },
    limit: 20,
  })
  const items = page.items

  const columns: ColumnsType<JobResponse> = [
    {
      title: '作业名',
      dataIndex: 'name',
      key: 'name',
      render: (value: string | null, record) => (
        <a onClick={() => navigate(`/jobs/${record.id}`)}>{value ?? record.id.slice(0, 8)}</a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => <StatusTag status={value} />,
    },
    {
      title: '优先级',
      dataIndex: 'priority',
      key: 'priority',
      width: 80,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (value: string | null) => formatTime(value),
    },
  ]

  return (
    <Card size="small" className="app-card">
      <Table
        size="small"
        rowKey="id"
        loading={page.loading}
        columns={columns}
        dataSource={items}
        pagination={false}
        locale={{ emptyText: <EmptyState description="这个项目还没有作业" /> }}
      />
      <LoadMore
        hasMore={page.hasMore}
        loading={page.loadingMore}
        count={items.length}
        onLoadMore={page.loadMore}
      />
    </Card>
  )
}
