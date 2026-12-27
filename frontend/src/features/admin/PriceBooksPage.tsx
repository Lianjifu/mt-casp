/**
 * 单价簿管理。
 *
 * **价簿里的条目才是重点**——价簿本身只是个壳，
 * 真正决定成本估算的是每条单价。所以点开就能看条目，
 * 不用猜这个价簿到底定了什么价。
 *
 * **已激活的价簿只读**——历史账单要对得上，改价只能新建版本。
 */

import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Drawer, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'

import { activatePriceBook, addPriceItem, createPriceBook, usePriceBooks } from '@/api/admin'
import type { Schemas } from '@/api/client'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

/** 可计价资源类型——后端只认这四种。 */
const RESOURCE_TYPES = [
  { value: 'CPU_CORE_HOUR', label: 'CPU 核时' },
  { value: 'GPU_HOUR', label: 'GPU 卡时' },
  { value: 'MEM_GB_HOUR', label: '内存 GB 时' },
  { value: 'STORAGE_GB_MONTH', label: '存储 GB 月' },
]

const RESOURCE_TYPE_LABEL: Record<string, string> = Object.fromEntries(
  RESOURCE_TYPES.map((item) => [item.value, item.label]),
)

const SCOPE_TYPES = [
  { value: 'GLOBAL', label: '全局' },
  { value: 'TENANT', label: '租户' },
  { value: 'RESOURCE_POOL', label: '资源池' },
]

const SCOPE_LABEL: Record<string, string> = Object.fromEntries(
  SCOPE_TYPES.map((item) => [item.value, item.label]),
)

export function PriceBooksPage() {
  const { message } = App.useApp()
  const books = usePriceBooks()
  const [open, setOpen] = useState(false)
  const [itemOpen, setItemOpen] = useState(false)
  const [target, setTarget] = useState<string>('')
  const [viewId, setViewId] = useState<string | undefined>()
  const [bookForm] = Form.useForm()
  const [itemForm] = Form.useForm()

  const items = useMemo(() => books.data ?? [], [books.data])

  const stats = useMemo(() => {
    const active = items.filter((book) => book.status === 'ACTIVE').length
    const draft = items.filter((book) => book.status === 'DRAFT').length
    const entries = items.reduce((sum, book) => sum + (book.items ?? []).length, 0)
    return { active, draft, entries }
  }, [items])

  const viewing = items.find((book) => book.id === viewId)

  const columns: ColumnsType<Schemas['PriceBookResponse']> = [
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => setViewId(record.id)}>{value}</a>
      ),
    },
    {
      title: '作用域',
      dataIndex: 'scope_type',
      key: 'scope_type',
      width: 120,
      render: (value: string) => (
        <Space direction="vertical" size={2}>
          <Tag>{SCOPE_LABEL[value] ?? value}</Tag>
        </Space>
      ),
    },
    {
      title: '币种',
      dataIndex: 'currency',
      key: 'currency',
      width: 90,
      render: (value: string) => <span className="tabular">{value}</span>,
    },
    {
      title: '生效期',
      key: 'effective',
      width: 200,
      render: (_, record) => (
        <span style={{ fontSize: 13 }}>
          {record.effective_from ?? '—'} ~ {record.effective_to ?? '长期'}
        </span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'green' : value === 'DRAFT' ? 'blue' : 'default'}>
          {value === 'ACTIVE' ? '已激活' : value === 'DRAFT' ? '草稿' : value}
        </Tag>
      ),
    },
    {
      title: '条目',
      key: 'items',
      width: 90,
      align: 'right',
      render: (_, record) => <span className="tabular">{(record.items ?? []).length}</span>,
    },
    {
      title: '操作',
      key: 'actions',
      width: 180,
      render: (_, record) => (
        <Space>
          <Button type="link" size="small" onClick={() => setViewId(record.id)}>
            查看条目
          </Button>
          <Button
            type="link"
            size="small"
            disabled={record.status === 'ACTIVE'}
            onClick={() => {
              setTarget(record.id)
              setItemOpen(true)
            }}
          >
            加条目
          </Button>
          <Button
            type="link"
            size="small"
            disabled={record.status === 'ACTIVE'}
            onClick={() =>
              activatePriceBook(record.id).then(
                () => {
                  message.success('价簿已激活——激活后不可再改')
                  void books.refetch()
                },
                (error) =>
                  message.error(error instanceof Error ? error.message : '激活失败'),
              )
            }
          >
            激活
          </Button>
        </Space>
      ),
    },
  ]

  const itemColumns: ColumnsType<Schemas['PriceItemResponse']> = [
    {
      title: '资源类型',
      dataIndex: 'resource_type',
      key: 'resource_type',
      render: (value: string) => (
        <Tag color="blue">{RESOURCE_TYPE_LABEL[value] ?? value}</Tag>
      ),
    },
    { title: '单位', dataIndex: 'unit', key: 'unit', width: 120 },
    {
      title: '单价',
      dataIndex: 'unit_price',
      key: 'unit_price',
      width: 120,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '最低计费',
      dataIndex: 'min_charge',
      key: 'min_charge',
      width: 120,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
  ]

  async function handleCreate() {
    const values = await bookForm.validateFields()
    try {
      await createPriceBook(values)
      message.success('价簿已创建')
      setOpen(false)
      bookForm.resetFields()
      void books.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  async function handleAddItem() {
    const values = await itemForm.validateFields()
    try {
      await addPriceItem(target, values)
      message.success('条目已添加')
      setItemOpen(false)
      itemForm.resetFields()
      void books.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '添加失败')
    }
  }

  return (
    <Page
      title="单价簿"
      description="成本估算的唯一依据；已激活的价簿只读，改动要新建版本。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => void books.refetch()}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建价簿
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="价簿" value={items.length} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="已激活" value={stats.active} suffix="个" hint="激活后只读" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="草稿" value={stats.draft} suffix="个" hint="可自由增删条目" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="单价条目" value={stats.entries} suffix="条" />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          className="app-table"
          rowKey="id"
          loading={books.isLoading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{ emptyText: <EmptyState description="还没有价簿" /> }}
        />
      </Card>

      <Drawer
        open={Boolean(viewing)}
        onClose={() => setViewId(undefined)}
        width={560}
        title={viewing ? `${viewing.name} · 单价条目` : '单价条目'}
        extra={
          viewing && viewing.status !== 'ACTIVE' ? (
            <Button
              size="small"
              onClick={() => {
                setTarget(viewing.id)
                setItemOpen(true)
              }}
            >
              加条目
            </Button>
          ) : null
        }
      >
        {viewing ? (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Space size={6} wrap>
              <Tag color={viewing.status === 'ACTIVE' ? 'green' : 'blue'}>
                {viewing.status === 'ACTIVE' ? '已激活' : '草稿'}
              </Tag>
              <Tag>{SCOPE_LABEL[viewing.scope_type] ?? viewing.scope_type}</Tag>
              <Tag>币种 {viewing.currency}</Tag>
              <Tag>
                {viewing.effective_from ?? '—'} ~ {viewing.effective_to ?? '长期'}
              </Tag>
            </Space>
            <Table
              size="small"
              className="app-table"
              rowKey="id"
              columns={itemColumns}
              dataSource={viewing.items ?? []}
              pagination={false}
              locale={{ emptyText: '这个价簿还没有条目' }}
            />
          </Space>
        ) : null}
      </Drawer>

      <Modal
        open={open}
        title="新建价簿"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        okText="创建"
        cancelText="取消"
      >
        <Form form={bookForm} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item
            name="scope_type"
            label="作用域"
            initialValue="GLOBAL"
            rules={[{ required: true }]}
          >
            <Select options={SCOPE_TYPES} />
          </Form.Item>
          <Form.Item
            name="scope_id"
            label="作用域对象 ID"
            extra="非全局价簿必须给出作用域对象"
          >
            <Input placeholder="租户 ID 或资源池 ID" />
          </Form.Item>
          <Form.Item name="currency" label="币种" initialValue="CNY">
            <Input />
          </Form.Item>
          <Form.Item
            name="effective_from"
            label="生效起始"
            rules={[{ required: true, message: '请填生效日期' }]}
          >
            <Input placeholder="2026-01-01" />
          </Form.Item>
          <Form.Item name="effective_to" label="生效截止">
            <Input placeholder="留空表示长期有效" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        open={itemOpen}
        title="新增单价条目"
        onCancel={() => setItemOpen(false)}
        onOk={() => void handleAddItem()}
        okText="添加"
        cancelText="取消"
      >
        <Form form={itemForm} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="resource_type" label="资源类型" rules={[{ required: true }]}>
            <Select options={RESOURCE_TYPES} placeholder="选择可计价资源" />
          </Form.Item>
          <Form.Item name="unit" label="单位" rules={[{ required: true }]}>
            <Input placeholder="core_hour" />
          </Form.Item>
          <Form.Item name="unit_price" label="单价" rules={[{ required: true }]}>
            <InputNumber style={{ width: '100%' }} min={0} step={0.01} />
          </Form.Item>
          <Form.Item name="min_charge" label="最低计费" initialValue={0}>
            <InputNumber style={{ width: '100%' }} min={0} step={0.01} />
          </Form.Item>
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
            激活后的价簿不能再加条目——要改价请新建一个版本。
          </Typography.Paragraph>
        </Form>
      </Modal>
    </Page>
  )
}
