/**
 * 知识库列表。
 *
 * **知识库是租户级的资料库**——不属于某个课题，
 * 因为同一份材料常常被多个课题引用。
 *
 * **列表按名称过滤而不是分页跳转**——资料库通常只有几个，
 * 找库比翻页更常用。
 */

import { DeleteOutlined, PlusOutlined, SearchOutlined } from '@ant-design/icons'
import { App, Button, Form, Input, Modal, Popconfirm, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { KnowledgeBase } from '@/api/knowledge'
import { useCreateKnowledgeBase, useDeleteKnowledgeBase } from '@/api/knowledge'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface CreateForm {
  name: string
  slug?: string
  description?: string
}

export function KnowledgeBaseListPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [query, setQuery] = useState('')
  const [form] = Form.useForm<CreateForm>()
  const create = useCreateKnowledgeBase()
  const remove = useDeleteKnowledgeBase()

  // 输入停顿一下再查——每敲一个字就发一次请求没意义
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(keyword.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [keyword])

  const page = useCursorPage<KnowledgeBase>('/api/v1/knowledge-bases', {
    query: query ? { q: query } : {},
    limit: 50,
  })
  const items = page.items

  const stats = useMemo(
    () => ({
      bases: items.length,
      documents: items.reduce((sum, base) => sum + (base.document_count ?? 0), 0),
      archived: items.filter((base) => base.status === 'ARCHIVED').length,
    }),
    [items],
  )

  const columns: ColumnsType<KnowledgeBase> = [
    {
      title: '知识库',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => navigate(`/knowledge/${record.id}`)}>{value}</a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 180,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '描述',
      dataIndex: 'description',
      key: 'description',
      render: (value: string | null) => value || '—',
    },
    {
      title: '文档',
      dataIndex: 'document_count',
      key: 'document_count',
      width: 100,
      align: 'right',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'ACTIVE' ? 'blue' : 'default'}>{value === 'ACTIVE' ? '启用' : '归档'}</Tag>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 160,
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" onClick={() => navigate(`/knowledge/${record.id}`)}>
            进入
          </Button>
          <Popconfirm
            title="删除知识库"
            description="库里的文档与切片会一并删除，且不可恢复。"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={async () => {
              await remove.mutateAsync(record.id)
              message.success('知识库已删除')
              page.reset()
            }}
          >
            <Button type="link" size="small" danger icon={<DeleteOutlined />}>
              删除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <Page
      title="知识库"
      description="按课题沉淀的资料与文档，支持关键词检索。"
      actions={
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            form.resetFields()
            setOpen(true)
          }}
        >
          新建知识库
        </Button>
      }
      filters={
        <Input
          allowClear
          prefix={<SearchOutlined />}
          placeholder="按名称搜索知识库"
          style={{ width: 280 }}
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
        />
      }
    >
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
          gap: 12,
          marginBottom: 16,
        }}
      >
        <StatCard title="知识库" value={stats.bases} suffix="个" />
        <StatCard title="文档" value={stats.documents} suffix="篇" />
        <StatCard title="已归档" value={stats.archived} suffix="个" />
      </div>

      <Table<KnowledgeBase>
        rowKey="id"
        columns={columns}
        dataSource={items}
        loading={page.loading}
        locale={{ emptyText: <EmptyState description="还没有知识库" /> }}
        pagination={false}
      />
      <LoadMore
        hasMore={page.hasMore}
        loading={page.loadingMore}
        count={items.length}
        onLoadMore={page.loadMore}
      />

      <Modal
        title="新建知识库"
        open={open}
        onCancel={() => setOpen(false)}
        okText="创建"
        cancelText="取消"
        confirmLoading={create.isPending}
        onOk={async () => {
          const values = await form.validateFields()
          await create.mutateAsync(values)
          message.success('知识库已创建')
          setOpen(false)
          page.reset()
        }}
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item
            name="name"
            label="名称"
            rules={[{ required: true, message: '请填写名称' }]}
          >
            <Input placeholder="例如：电子结构计算手册" />
          </Form.Item>
          <Form.Item name="slug" label="标识" extra="留空则由名称自动生成">
            <Input placeholder="例如：dft-handbook" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} placeholder="这个知识库放什么" />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
