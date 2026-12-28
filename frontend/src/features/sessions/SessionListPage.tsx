/**
 * 交互式会话列表。
 *
 * **会话是有时限的活口**——时限到了节点自动回收，
 * 所以列表上要能一眼看出"还剩多久"。
 *
 * **倒计时自己走**——页面每秒重算一次剩余时限，
 * 不然数字停在打开页面的那一刻，用户以为还能用。
 *
 * **状态卡就是筛选器**——用户找的是"哪些还在跑""哪些分配失败了"，
 * 点一下卡片比去下拉框里翻状态快。
 */

import { DesktopOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useProjects } from '@/api/projects'
import { useCreateSession, useReleaseSession, type InteractiveSessionResponse } from '@/api/sessions'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { sessionStatusMeta } from '@/constants/status'
import { useNow } from '@/hooks/useNow'

interface CreateForm {
  name: string
  project_id: string
  image?: string
  cpu_cores: number
  mem_mb: number
  ttl_minutes: number
}

/** 会话状态——后端就这几个值。 */
const SESSION_STATUSES = ['PENDING', 'RUNNING', 'EXPIRED', 'RELEASED', 'FAILED']

/** 还在流程里的状态——这些会话节点还占着资源。 */
const ACTIVE_STATUSES = ['PENDING', 'RUNNING']

/** 剩余秒数。**没有到期时间就返回 null**——不代表还有无限时间。 */
function remainingSeconds(
  session: InteractiveSessionResponse,
  now: number,
): number | null {
  if (!session.expires_at || session.status !== 'RUNNING') {
    return null
  }
  return Math.max(0, Math.round((new Date(session.expires_at).getTime() - now) / 1000))
}

function formatRemaining(seconds: number | null): string {
  if (seconds === null) {
    return '—'
  }
  if (seconds <= 0) {
    return '已到期'
  }
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (hours > 0) {
    return `${hours} 小时 ${minutes} 分`
  }
  return `${minutes} 分 ${seconds % 60} 秒`
}

export function SessionListPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [status, setStatus] = useState<string | undefined>()
  const [form] = Form.useForm<CreateForm>()
  const create = useCreateSession()
  const release = useReleaseSession()
  const projects = useProjects()
  // 倒计时每秒走一格
  const now = useNow(1_000)
  const [hasActive, setHasActive] = useState(false)

  const page = useCursorPage<InteractiveSessionResponse>('/api/v1/sessions', {
    query: status ? { status } : {},
    limit: 50,
    // **有会话在跑就勤快点**——节点到点会被回收，页面不刷新就看不到
    pollInterval: hasActive ? 5_000 : 15_000,
  })
  const items = page.items

  useEffect(() => {
    setHasActive(items.some((item) => ACTIVE_STATUSES.includes(item.status)))
  }, [items])

  const projectName = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  const stats = useMemo(() => {
    const running = items.filter((item) => item.status === 'RUNNING').length
    const expired = items.filter((item) => item.status === 'EXPIRED').length
    const failed = items.filter((item) => item.status === 'FAILED').length
    return { running, expired, failed }
  }, [items])

  const columns: ColumnsType<InteractiveSessionResponse> = [
    {
      title: '会话',
      key: 'name',
      width: 200,
      render: (_, record) => (
        <div className="job-cell">
          <div className="job-cell__title">
            <a
              onClick={(event) => {
                event.stopPropagation()
                navigate(`/sessions/${record.id}`)
              }}
            >
              {record.name}
            </a>
          </div>
          <div className="job-cell__chips">
            <Typography.Text className="job-cell__id" ellipsis>
              {record.image}
            </Typography.Text>
          </div>
          {record.error_message ? (
            <div className="job-cell__error">{record.error_message}</div>
          ) : null}
        </div>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => <StatusTag status={value} kind="session" />,
    },
    {
      title: '节点',
      dataIndex: 'node_name',
      key: 'node_name',
      width: 200,
      // **节点名是容器 ID，一长串**——放不下就截断，悬停看全的
      ellipsis: true,
      render: (value: string | null) =>
        value ? (
          <Tooltip title={value}>
            <Typography.Text style={{ fontSize: 12 }}>{value}</Typography.Text>
          </Tooltip>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            —
          </Typography.Text>
        ),
    },
    {
      title: '项目',
      dataIndex: 'project_id',
      key: 'project_id',
      width: 140,
      render: (value: string) => projectName.get(value) ?? '—',
    },
    {
      title: '资源',
      key: 'resources',
      width: 130,
      render: (_, record) => (
        <span className="tabular">
          {record.cpu_cores} 核 · {Math.round(record.mem_mb / 1024)} GB
        </span>
      ),
    },
    {
      title: '剩余时限',
      key: 'remaining',
      width: 130,
      render: (_, record) => {
        const remaining = remainingSeconds(record, now)
        // **快到期了要显眼**——用户得有时间反应
        const urgent = remaining !== null && remaining > 0 && remaining < 600
        return (
          <span className={urgent ? 'session-remaining--urgent tabular' : 'tabular'}>
            {formatRemaining(remaining)}
          </span>
        )
      },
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
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_, record) => (
        <Space size={4}>
          {/* **行本身可点进详情**——操作按钮要拦住冒泡，
              否则点「释放」会先跳走，确认框根本没机会出现 */}
          <Button
            type="link"
            size="small"
            onClick={(event) => {
              event.stopPropagation()
              navigate(`/sessions/${record.id}`)
            }}
          >
            进入
          </Button>
          {record.status === 'RELEASED' || record.status === 'EXPIRED' ? null : (
            <Popconfirm
              title="释放这个会话？"
              description="节点上的进程会终止，计算节点随即回收。"
              okText="释放"
              okButtonProps={{ danger: true }}
              cancelText="再想想"
              onConfirm={async () => {
                try {
                  await release.mutateAsync(record.id)
                  message.success('会话已释放')
                  page.refresh()
                } catch (error) {
                  message.error(error instanceof Error ? error.message : '释放失败')
                }
              }}
            >
              {/* **确认框的触发按钮也拦住冒泡**——Popconfirm 会接管子按钮的
                  onClick，靠按钮自己拦不一定拦得住 */}
              <span onClick={(event) => event.stopPropagation()}>
                <Button type="link" size="small" danger>
                  释放
                </Button>
              </span>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ]

  async function handleCreate() {
    const values = await form.validateFields()
    try {
      await create.mutateAsync({
        name: values.name,
        project_id: values.project_id,
        image: values.image || undefined,
        cpu_cores: values.cpu_cores,
        mem_mb: values.mem_mb,
        gpu_count: 0,
        ttl_seconds: Math.round(values.ttl_minutes * 60),
      })
      message.success('会话已创建')
      setOpen(false)
      form.resetFields()
      page.reset()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  /** 点状态卡即筛选——**再点一次同一个就取消**。 */
  function toggleStatus(next: string) {
    setStatus((current) => (current === next ? undefined : next))
  }

  return (
    <Page
      title="交互式会话"
      description="临时分配一台计算节点，在时限内开放 SSH 与 Web 终端——手动调试、可视化调参、实时看仿真过程。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={page.refresh} loading={page.refreshing}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建会话
          </Button>
        </Space>
      }
      filters={
        <Select
          allowClear
          placeholder="全部状态"
          style={{ minWidth: 200 }}
          value={status}
          onChange={setStatus}
          options={SESSION_STATUSES.map((value) => ({
            value,
            label: sessionStatusMeta(value).label,
          }))}
        />
      }
    >
      <div className="job-stats">
        <StatCard
          title="会话"
          value={items.length}
          suffix="个"
          hint="已加载"
          icon={<DesktopOutlined />}
          onClick={() => setStatus(undefined)}
        />
        <StatCard
          title="运行中"
          value={stats.running}
          suffix="个"
          valueStyle={stats.running > 0 ? { color: 'var(--success)' } : undefined}
          onClick={stats.running > 0 || status === 'RUNNING' ? () => toggleStatus('RUNNING') : undefined}
        />
        <StatCard
          title="已过期"
          value={stats.expired}
          suffix="个"
          onClick={stats.expired > 0 || status === 'EXPIRED' ? () => toggleStatus('EXPIRED') : undefined}
        />
        <StatCard
          title="分配失败"
          value={stats.failed}
          suffix="个"
          valueStyle={stats.failed > 0 ? { color: 'var(--danger)' } : undefined}
          onClick={stats.failed > 0 || status === 'FAILED' ? () => toggleStatus('FAILED') : undefined}
        />
      </div>

      <Card size="small" className="app-card">
        <Table
          className="app-table"
          rowKey="id"
          loading={page.loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{
            emptyText: (
              <EmptyState filtered={Boolean(status)} onClearFilters={() => setStatus(undefined)} />
            ),
          }}
          onRow={(record) => ({
            className: 'clickable-row',
            onClick: (event) => {
              // **行里的按钮、链接与弹层自己管自己的事**——
              // Popconfirm 的确认框渲染在 Portal 里，事件却按 React 树往上冒，
              // 点「释放」的确认按钮会先把整行点进详情页
              const target = event.target as HTMLElement
              if (target.closest('button, a, .ant-popconfirm')) {
                return
              }
              navigate(`/sessions/${record.id}`)
            },
          })}
        />
        <LoadMore
          hasMore={page.hasMore}
          loading={page.loadingMore}
          count={items.length}
          unit="个"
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

      <Modal
        open={open}
        title="新建交互式会话"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={create.isPending}
        okText="创建"
        destroyOnHidden
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{ cpu_cores: 2, mem_mb: 4096, ttl_minutes: 60 }}
        >
          <Form.Item
            name="name"
            label="会话名称"
            rules={[{ required: true, message: '请填写会话名称' }]}
          >
            <Input placeholder="例如：调参会话" />
          </Form.Item>
          <Form.Item
            name="project_id"
            label="项目"
            rules={[{ required: true, message: '请选择项目' }]}
          >
            <Select
              placeholder="选择项目"
              options={(projects.data?.items ?? []).map((project) => ({
                value: project.id,
                label: project.name,
              }))}
            />
          </Form.Item>
          <Form.Item name="image" label="运行环境镜像" extra="留空用平台默认镜像">
            <Input placeholder="mtcasp-session:local" />
          </Form.Item>
          <Space size={16} style={{ display: 'flex' }}>
            <Form.Item name="cpu_cores" label="CPU 核数">
              <InputNumber min={1} max={64} style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="mem_mb" label="内存（MB）">
              <InputNumber min={512} max={1048576} step={512} style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="ttl_minutes" label="时限（分钟）">
              <InputNumber min={1} max={1440} style={{ width: 120 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>
    </Page>
  )
}
