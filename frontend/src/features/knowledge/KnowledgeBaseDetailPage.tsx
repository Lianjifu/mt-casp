/**
 * 知识库详情：文档与检索。
 *
 * **上传与录入是两条路**——上传给已经写好的文档，
 * 录入给临时补的一段说明；两条路最后都落到切片上。
 *
 * **检索结果单独一栏**——命中的是正文片段，
 * 跟文档清单混在一张表里会看不清命中在哪。
 */

import { DeleteOutlined, LeftOutlined, PlusOutlined, SearchOutlined, UploadOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Form,
  Input,
  List,
  Modal,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import type { KnowledgeDocument, KnowledgeHit } from '@/api/knowledge'
import {
  useCreateKnowledgeDocument,
  useDeleteKnowledgeDocument,
  useKnowledgeBase,
  useKnowledgeDocuments,
  useSearchKnowledgeBase,
  useUploadKnowledgeDocument,
} from '@/api/knowledge'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface DocumentForm {
  title: string
  content: string
}

const ACCEPTED = '.txt,.md,.markdown'

export function KnowledgeBaseDetailPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const { kbId } = useParams<{ kbId: string }>()
  const [keyword, setKeyword] = useState('')
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<DocumentForm>()

  const base = useKnowledgeBase(kbId)
  const documents = useKnowledgeDocuments(kbId, { limit: 100 })
  const hits = useSearchKnowledgeBase(kbId, query)
  const createDocument = useCreateKnowledgeDocument(kbId)
  const removeDocument = useDeleteKnowledgeDocument(kbId)
  const upload = useUploadKnowledgeDocument(kbId)

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(keyword.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [keyword])

  const columns: ColumnsType<KnowledgeDocument> = [
    {
      title: '标题',
      dataIndex: 'title',
      key: 'title',
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 100,
      render: (value: string) => (
        <Tag color={value === 'UPLOAD' ? 'blue' : 'default'}>
          {value === 'UPLOAD' ? '上传' : '录入'}
        </Tag>
      ),
    },
    {
      title: '文件名',
      dataIndex: 'filename',
      key: 'filename',
      width: 200,
      render: (value: string | null) => value || '—',
    },
    {
      title: '大小',
      dataIndex: 'size_bytes',
      key: 'size_bytes',
      width: 110,
      align: 'right',
      render: (value: number) => (value > 0 ? `${(value / 1024).toFixed(1)} KB` : '—'),
    },
    {
      title: '切片',
      dataIndex: 'chunk_count',
      key: 'chunk_count',
      width: 90,
      align: 'right',
    },
    {
      title: '操作',
      key: 'actions',
      width: 100,
      render: (_, record) => (
        <Popconfirm
          title="删除文档"
          description="文档与它的切片会一并删除。"
          okText="删除"
          okButtonProps={{ danger: true }}
          cancelText="取消"
          onConfirm={async () => {
            await removeDocument.mutateAsync(record.id)
            message.success('文档已删除')
          }}
        >
          <Button type="link" size="small" danger icon={<DeleteOutlined />}>
            删除
          </Button>
        </Popconfirm>
      ),
    },
  ]

  const hitList = hits.data ?? []

  return (
    <Page
      title={base.data?.name ?? '知识库'}
      description={base.data?.description ?? '按课题沉淀的资料与文档。'}
      actions={
        <Space>
          <Button icon={<LeftOutlined />} onClick={() => navigate('/knowledge')}>
            返回
          </Button>
          <Upload
            accept={ACCEPTED}
            showUploadList={false}
            beforeUpload={(file) => {
              void upload
                .mutateAsync({ filename: file.name, file })
                .then(() => message.success('文档已上传'))
                .catch(() => message.error('上传失败'))
              return false
            }}
          >
            <Button icon={<UploadOutlined />} loading={upload.isPending}>
              上传文档
            </Button>
          </Upload>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => {
              form.resetFields()
              setOpen(true)
            }}
          >
            新增文档
          </Button>
        </Space>
      }
      filters={
        <Input
          allowClear
          prefix={<SearchOutlined />}
          placeholder="在知识库里检索"
          style={{ width: 320 }}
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
        <StatCard title="文档" value={base.data?.document_count ?? 0} suffix="篇" />
        <StatCard
          title="切片"
          value={(documents.data?.items ?? []).reduce((sum, item) => sum + item.chunk_count, 0)}
          suffix="块"
        />
        <StatCard
          title="命中"
          value={hitList.length}
          suffix="条"
          hint={query ? `检索“${query}”` : '输入关键词开始检索'}
        />
      </div>

      {query ? (
        <div style={{ marginBottom: 20 }}>
          <Typography.Title level={5} style={{ marginTop: 0 }}>
            检索结果
          </Typography.Title>
          <List
            bordered
            dataSource={hitList}
            locale={{ emptyText: <EmptyState description="没有命中的内容" /> }}
            renderItem={(hit: KnowledgeHit) => (
              <List.Item>
                <List.Item.Meta
                  title={
                    <Space size={8}>
                      <span>{hit.document_title}</span>
                      <Tag>第 {hit.ordinal + 1} 块</Tag>
                      <Tag color="blue">得分 {hit.score}</Tag>
                    </Space>
                  }
                  description={hit.snippet}
                />
              </List.Item>
            )}
          />
        </div>
      ) : null}

      <Table<KnowledgeDocument>
        rowKey="id"
        columns={columns}
        dataSource={documents.data?.items ?? []}
        loading={documents.isLoading}
        pagination={false}
        locale={{ emptyText: <EmptyState description="还没有文档" /> }}
      />

      <Modal
        title="新增文档"
        open={open}
        onCancel={() => setOpen(false)}
        okText="保存"
        cancelText="取消"
        confirmLoading={createDocument.isPending}
        onOk={async () => {
          const values = await form.validateFields()
          await createDocument.mutateAsync(values)
          message.success('文档已保存')
          setOpen(false)
        }}
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="title" label="标题" rules={[{ required: true, message: '请填写标题' }]}>
            <Input placeholder="例如：收敛判据说明" />
          </Form.Item>
          <Form.Item
            name="content"
            label="正文"
            rules={[{ required: true, message: '请填写正文' }]}
          >
            <Input.TextArea rows={8} placeholder="粘贴文档正文" />
          </Form.Item>
        </Form>
      </Modal>

      <div style={{ marginTop: 12 }}>
        <Link to="/knowledge">← 返回知识库列表</Link>
      </div>
    </Page>
  )
}
