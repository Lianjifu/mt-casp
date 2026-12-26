/** 单价簿管理。已激活的价簿只读——改动要新建版本。 */

import { App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { Schemas } from '@/api/client'
import { activatePriceBook, addPriceItem, createPriceBook, usePriceBooks } from '@/api/admin'
import { PageHeader } from '@/components/common/PageHeader'

export function PriceBooksPage() {
  const { message } = App.useApp()
  const books = usePriceBooks()
  const [open, setOpen] = useState(false)
  const [itemOpen, setItemOpen] = useState(false)
  const [target, setTarget] = useState<string>('')
  const [bookForm] = Form.useForm()
  const [itemForm] = Form.useForm()

  const columns: ColumnsType<Schemas['PriceBookResponse']> = [
    { title: '名称', dataIndex: 'name', key: 'name' },
    { title: '作用域', dataIndex: 'scope_type', key: 'scope_type', width: 110 },
    { title: '币种', dataIndex: 'currency', key: 'currency', width: 90 },
    {
      title: '生效期',
      key: 'effective',
      width: 200,
      render: (_, record) => (
        <TypographyText>
          {record.effective_from ?? '—'} ~ {record.effective_to ?? '长期'}
        </TypographyText>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'green' : 'default'}>{value}</Tag>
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
      width: 160,
      render: (_, record) => (
        <Space>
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
                () => message.success('价簿已激活——激活后不可再改'),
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

  async function handleCreate() {
    const values = await bookForm.validateFields()
    try {
      await createPriceBook(values)
      message.success('价簿已创建')
      setOpen(false)
      bookForm.resetFields()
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
    } catch (error) {
      message.error(error instanceof Error ? error.message : '添加失败')
    }
  }

  return (
    <Card>
      <PageHeader
        title="单价簿"
        description="成本估算的唯一依据；已激活的价簿只读，改动要新建版本。"
        extra={
          <Button type="primary" onClick={() => setOpen(true)}>
            新建价簿
          </Button>
        }
      />
      <Table
        rowKey="id"
        loading={books.isLoading}
        columns={columns}
        dataSource={books.data ?? []}
        pagination={false}
      />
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
          <Form.Item name="scope_type" label="作用域" initialValue="PLATFORM" rules={[{ required: true }]}>
            <Select
              options={[
                { value: 'PLATFORM', label: '平台' },
                { value: 'TENANT', label: '租户' },
                { value: 'CLUSTER', label: '集群' },
              ]}
            />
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
            <Input placeholder="CORE_HOUR" />
          </Form.Item>
          <Form.Item name="unit" label="单位" rules={[{ required: true }]}>
            <Input placeholder="core_hour" />
          </Form.Item>
          <Form.Item name="unit_price" label="单价" rules={[{ required: true }]}>
            <InputNumber style={{ width: '100%' }} min={0} step={0.01} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  )
}

function TypographyText({ children }: { children: React.ReactNode }) {
  return <span style={{ fontSize: 13 }}>{children}</span>
}
