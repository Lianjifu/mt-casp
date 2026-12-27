/**
 * 交互式会话列表。
 *
 * **会话是有时限的活口**——时限到了节点自动回收，
 * 所以列表上要能一眼看出"还剩多久"。
 */

import { DesktopOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useCursorPage } from '@/api/useCursorPage'
import { useProjects } from '@/api/projects'
import { useCreateSession, useReleaseSession, type InteractiveSessionResponse } from '@/api/sessions'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface CreateForm {
  name: string
  project_id: string
  image?: string
  cpu_cores: number
  mem_mb: number
  ttl_minutes: number
}

const STATUS_META: Record<string, { label: string; color: string }> = {
  PENDING: { label: '分配中', color: 'processing' },
  RUNNING: { label: '运行中', color: 'green' },
  EXPIRED: { label: '已过期', color: 'default' },
  RELEASED: { label: '已释放', color: 'default' },
  FAILED: { label: '分配失败', color: 'red' },
}

function statusMeta(status: string) {
  return STATUS_META[status] ?? { label: status, color: 'default' }
}

/** 剩余秒数。**没有到期时间就返回 null**——不代表还有无限时间。 */
function remainingSeconds(session: InteractiveSessionResponse): number | null {
  if (!session.expires_at || session.status !== 'RUNNING') {
    return null
  }
  return Math.max(0, Math.round((new Date(session.expires_at).getTime() - Date.now()) / 1000))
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
  const [form] = Form.useForm<CreateForm>()
  const create = useCreateSession()
  const release = useReleaseSession()
  const projects = useProjects()

  const page = useCursorPage<InteractiveSessionResponse>('/api/v1/sessions', { limit: 50 })
  const items = page.items

  const stats = useMemo(() => {
    const running = items.filter((item) => item.status === 'RUNNING').length
    const expired = items.filter((item) => item.status === 'EXPIRED').length
    const failed = items.filter((item) => item.status === 'FAILED').length
    return { running, expired, failed }
  }, [items])

  const columns: ColumnsType<InteractiveSessionResponse> = [
    {
      title: '会话',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a
          onClick={(event) => {
            event.stopPropagation()
            navigate(`/sessions/${record.id}`)
          }}
        >
          {value}
        </a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => {
        const meta = statusMeta(value)
        return <Tag color={meta.color}>{meta.label}</Tag>
      },
    },
    {
      title: '节点',
      dataIndex: 'node_name',
      key: 'node_name',
      width: 200,
      render: (value: string | null) =>
        value ? (
          <Typography.Text style={{ fontSize: 12 }}>{value}</Typography.Text>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            —
          </Typography.Text>
        ),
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
      render: (_, record) => (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {formatRemaining(remainingSeconds(record))}
        </Typography.Text>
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
      title: '操作',
      key: 'actions',
      width: 140,
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" onClick={() => navigate(`/sessions/${record.id}`)}>
            进入
          </Button>
          <Button
            type="link"
            size="small"
            danger
            disabled={record.status === 'RELEASED' || record.status === 'EXPIRED'}
            onClick={async (event) => {
              event.stopPropagation()
              try {
                await release.mutateAsync(record.id)
                message.success('会话已释放')
                page.reset()
              } catch (error) {
                message.error(error instanceof Error ? error.message : '释放失败')
              }
            }}
          >
            释放
          </Button>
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

  return (
    <Page
      title="交互式会话"
      description="临时分配一台计算节点，在时限内开放 SSH 与 Web 终端——手动调试、可视化调参、实时看仿真过程。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={page.reset}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建会话
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="会话" value={items.length} suffix="个" icon={<DesktopOutlined />} />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="运行中" value={stats.running} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="已过期" value={stats.expired} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="分配失败"
            value={stats.failed}
            suffix="个"
            valueStyle={stats.failed > 0 ? { color: 'var(--danger)' } : undefined}
          />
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
          locale={{ emptyText: <EmptyState description="还没有交互式会话" /> }}
          onRow={(record) => ({
            className: 'clickable-row',
            onClick: () => navigate(`/sessions/${record.id}`),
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
