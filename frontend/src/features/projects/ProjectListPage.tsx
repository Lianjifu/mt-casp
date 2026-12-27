/**
 * 项目列表。
 *
 * **列表只显示用户有权限的项目**——后端已按可见项目过滤，
 * 前端不做二次过滤。
 *
 * **搜索与筛选只在已加载的那一页上做**——后端列表接口没有 `q` 参数，
 * 硬编一个"全文检索"会让人以为翻不到的项目不存在；
 * 所以这里明说"在已加载的项目中搜索"。
 */

import { PlusOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  Form,
  Input,
  Modal,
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

import type { ProjectResponse } from '@/api/common'
import { useCursorPage } from '@/api/useCursorPage'
import { useCreateProject } from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { useAuthStore } from '@/store/auth'

interface CreateForm {
  name: string
  slug?: string
  description?: string
}

/** 项目状态的展示色——只有 ACTIVE 之外的一律按"停用"处理。 */
function statusColor(status: string): string {
  return status === 'ACTIVE' ? 'green' : 'default'
}

export function ProjectListPage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [form] = Form.useForm<CreateForm>()
  const [open, setOpen] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [status, setStatus] = useState<string | undefined>()
  const create = useCreateProject()
  const capabilities = useAuthStore((state) => state.capabilities)

  const page = useCursorPage<ProjectResponse>('/api/v1/projects', { limit: 50 })
  const items = page.items

  /** 状态选项取自已加载的项目——后端没有给项目状态的枚举清单。 */
  const statusOptions = useMemo(() => {
    const set = new Set(items.map((item) => item.status))
    return [...set].map((value) => ({ value, label: value }))
  }, [items])

  const filtered = useMemo(() => {
    const needle = keyword.trim().toLowerCase()
    return items.filter((item) => {
      if (status && item.status !== status) {
        return false
      }
      if (!needle) {
        return true
      }
      return (
        item.name.toLowerCase().includes(needle) || item.slug.toLowerCase().includes(needle)
      )
    })
  }, [items, keyword, status])

  const stats = useMemo(() => {
    const active = items.filter((item) => item.status === 'ACTIVE').length
    return { total: items.length, active, inactive: items.length - active }
  }, [items])

  const columns: ColumnsType<ProjectResponse> = [
    {
      title: '项目名',
      dataIndex: 'name',
      key: 'name',
      sorter: (a, b) => a.name.localeCompare(b.name, 'zh-CN'),
      render: (value: string, record) => (
        <a onClick={() => navigate(`/projects/${record.id}`)}>{value}</a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 160,
      render: (value: string | null) => <Tag>{value ?? '—'}</Tag>,
    },
    {
      title: '描述',
      dataIndex: 'description',
      key: 'description',
      ellipsis: true,
      render: (value: string | null) => value ?? '—',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => <Tag color={statusColor(value)}>{value}</Tag>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      sorter: (a, b) =>
        new Date(a.created_at ?? 0).getTime() - new Date(b.created_at ?? 0).getTime(),
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
  ]

  const hasFilter = Boolean(keyword.trim()) || Boolean(status)

  function clearFilters() {
    setKeyword('')
    setStatus(undefined)
  }

  async function handleCreate() {
    const values = await form.validateFields()
    try {
      const created = await create.mutateAsync(values)
      message.success('项目已创建')
      setOpen(false)
      form.resetFields()
      navigate(`/projects/${created.id}`)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  return (
    <Page
      title="项目管理"
      description="项目是数据与权限的边界——任务、文件与用量都挂在项目下。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={page.reset}>
            刷新
          </Button>
          {capabilities.includes('project.write') ? (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
              新建项目
            </Button>
          ) : null}
        </Space>
      }
      filters={
        <>
          <Input
            prefix={<SearchOutlined />}
            placeholder="在已加载的项目中搜索名称或标识"
            allowClear
            style={{ width: 260 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <Select
            allowClear
            placeholder="全部状态"
            style={{ minWidth: 140 }}
            value={status}
            onChange={setStatus}
            options={statusOptions}
          />
          {hasFilter ? (
            <Button type="link" onClick={clearFilters}>
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="已加载项目" value={stats.total} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="活跃" value={stats.active} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="非活跃" value={stats.inactive} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="当前筛选"
            value={filtered.length}
            suffix="个"
            hint={hasFilter ? '已按条件过滤' : '未设置筛选条件'}
          />
        </Col>
      </Row>

      <Card className="app-card" size="small">
        <Table
          rowKey="id"
          size="middle"
          loading={page.loading}
          columns={columns}
          dataSource={filtered}
          pagination={false}
          locale={{
            emptyText: (
              <EmptyState
                filtered={hasFilter}
                onClearFilters={clearFilters}
                description={hasFilter ? undefined : '还没有项目'}
              />
            ),
          }}
          onRow={(record) => ({
            className: 'clickable-row',
            onClick: () => navigate(`/projects/${record.id}`),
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
        title="新建项目"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={create.isPending}
        okText="创建"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item
            name="name"
            label="项目名"
            rules={[{ required: true, message: '请输入项目名' }]}
          >
            <Input placeholder="例如：第一性原理" />
          </Form.Item>
          <Form.Item name="slug" label="标识" extra="留空由平台生成；只能用小写字母、数字与连字符">
            <Input placeholder="dft" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
