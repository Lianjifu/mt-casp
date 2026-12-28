/**
 * 知识库详情：检索与文档。
 *
 * **检索结果单独一栏**——命中的是正文片段，跟文档清单混在一张表里
 * 看不出命中在哪。命中里把关键词标出来，用户才知道为什么是这一条。
 *
 * **文档清单用云盘式的条目**——文档就是"文件"，
 * 一个图标加标题，比五列表格好认。
 *
 * **切片抽屉**——检索是按块算的，用户得能看见"这份文档被切成了什么"，
 * 否则命中位置是一片黑。
 */

import {
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  InboxOutlined,
  LeftOutlined,
  MoreOutlined,
  PlusOutlined,
  SearchOutlined,
  UploadOutlined,
} from '@ant-design/icons'
import {
  App,
  Button,
  Drawer,
  Dropdown,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Space,
  Tag,
  Typography,
  Upload,
} from 'antd'
import type { MenuProps } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import type { KnowledgeDocument, KnowledgeHit } from '@/api/knowledge'
import {
  useCreateKnowledgeDocument,
  useDeleteKnowledgeDocument,
  useDocumentChunks,
  useKnowledgeBase,
  useKnowledgeDocuments,
  useSearchKnowledgeBase,
  useUpdateKnowledgeBase,
  useUploadKnowledgeDocument,
} from '@/api/knowledge'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { coverOf } from './kbCover'

interface DocumentForm {
  title: string
  content: string
}

interface RenameForm {
  name: string
}

const ACCEPTED = '.txt,.md,.markdown'

/** 转义正则元字符——用户搜的词里可能有 `(`、`+`。 */
function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * 把关键词标出来。
 *
 * **不用 `dangerouslySetInnerHTML`**——搜索词是用户输入的，
 * 直接插进 HTML 就是注入口。这里拆成 React 节点，只加 `<mark>`。
 */
function highlight(text: string, terms: string[]): ReactNode {
  const valid = terms.map((term) => term.trim()).filter(Boolean)
  if (valid.length === 0) {
    return text
  }
  const pattern = valid.map(escapeRegExp).join('|')
  const parts = text.split(new RegExp(`(${pattern})`, 'gi'))
  const lowered = valid.map((term) => term.toLowerCase())
  return parts.map((part, index) =>
    lowered.includes(part.toLowerCase()) ? (
      <mark key={index} className="kb-hit__mark">
        {part}
      </mark>
    ) : (
      <span key={index}>{part}</span>
    ),
  )
}

function formatSize(bytes: number): string {
  if (bytes <= 0) {
    return '—'
  }
  if (bytes < 1024) {
    return `${bytes} B`
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`
  }
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export function KnowledgeBaseDetailPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const { kbId } = useParams<{ kbId: string }>()
  const [keyword, setKeyword] = useState('')
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [chunkDocId, setChunkDocId] = useState<string | null>(null)
  const [form] = Form.useForm<DocumentForm>()
  const [renameForm] = Form.useForm<RenameForm>()

  const base = useKnowledgeBase(kbId)
  const documents = useKnowledgeDocuments(kbId, { limit: 100 })
  const hits = useSearchKnowledgeBase(kbId, query)
  const createDocument = useCreateKnowledgeDocument(kbId)
  const removeDocument = useDeleteKnowledgeDocument(kbId)
  const upload = useUploadKnowledgeDocument(kbId)
  const updateBase = useUpdateKnowledgeBase(kbId)
  const chunks = useDocumentChunks(kbId, chunkDocId ?? undefined)

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(keyword.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [keyword])

  const docList = useMemo(() => documents.data?.items ?? [], [documents.data])
  const hitList = hits.data ?? []
  const terms = useMemo(() => query.split(/\s+/).filter(Boolean), [query])

  const chunkTotal = useMemo(
    () => docList.reduce((sum, item) => sum + item.chunk_count, 0),
    [docList],
  )

  const chunkDoc = docList.find((item) => item.id === chunkDocId) ?? null

  function documentMenu(doc: KnowledgeDocument): MenuProps['items'] {
    return [
      {
        key: 'chunks',
        icon: <FileTextOutlined />,
        label: '查看切片',
        onClick: () => setChunkDocId(doc.id),
      },
      { type: 'divider' },
      {
        key: 'delete',
        icon: <DeleteOutlined />,
        danger: true,
        label: '删除',
        onClick: async () => {
          await removeDocument.mutateAsync(doc.id)
          message.success('文档已删除')
        },
      },
    ]
  }

  return (
    <Page
      title={base.data?.name ?? '知识库'}
      description={base.data?.description ?? '按课题沉淀的资料与文档。'}
      actions={
        <Space wrap>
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
      {/* ---- 知识库信息卡 ---- */}
      <div className="kb-info">
        <div className="kb-info__cover" style={{ background: coverOf(base.data?.slug ?? '') }}>
          <FileTextOutlined />
        </div>
        <div className="kb-info__main">
          <Space size={8} wrap>
            <Typography.Text strong style={{ fontSize: 16 }}>
              {base.data?.name ?? '—'}
            </Typography.Text>
            <Tag>{base.data?.slug}</Tag>
            {base.data?.status === 'ARCHIVED' ? <Tag color="default">已归档</Tag> : null}
          </Space>
          <div className="kb-info__desc">{base.data?.description || '还没有描述'}</div>
          <Space size={18} className="kb-info__stats">
            <span>
              <b>{base.data?.document_count ?? 0}</b> 篇文档
            </span>
            <span>
              <b>{chunkTotal}</b> 块切片
            </span>
          </Space>
        </div>
        <div className="kb-info__actions">
          <Button
            size="small"
            icon={<EditOutlined />}
            onClick={() => {
              renameForm.setFieldsValue({ name: base.data?.name ?? '' })
              setRenaming(true)
            }}
          >
            重命名
          </Button>
          <Popconfirm
            title={base.data?.status === 'ARCHIVED' ? '启用知识库' : '归档知识库'}
            description={
              base.data?.status === 'ARCHIVED'
                ? '启用后它会回到可用列表。'
                : '归档后不再出现在常用列表里，文档保留。'
            }
            okText="确定"
            cancelText="取消"
            onConfirm={async () => {
              await updateBase.mutateAsync({
                status: base.data?.status === 'ARCHIVED' ? 'ACTIVE' : 'ARCHIVED',
              })
              message.success(base.data?.status === 'ARCHIVED' ? '已启用' : '已归档')
            }}
          >
            <Button
              size="small"
              icon={<InboxOutlined />}
              loading={updateBase.isPending}
            >
              {base.data?.status === 'ARCHIVED' ? '启用' : '归档'}
            </Button>
          </Popconfirm>
        </div>
      </div>

      <div className="kb-stats">
        <StatCard title="文档" value={base.data?.document_count ?? 0} suffix="篇" />
        <StatCard title="切片" value={chunkTotal} suffix="块" />
        <StatCard
          title="命中"
          value={hitList.length}
          suffix="条"
          hint={query ? `检索“${query}”` : '输入关键词开始检索'}
        />
      </div>

      {/* ---- 检索结果 ---- */}
      {query ? (
        <section className="kb-section">
          <Typography.Title level={5} className="kb-section__title">
            检索结果
          </Typography.Title>
          {hitList.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={`没有匹配「${query}」的内容`}
            />
          ) : (
            <div className="kb-hits">
              {hitList.map((hit: KnowledgeHit) => (
                <button
                  key={hit.chunk_id}
                  type="button"
                  className="kb-hit"
                  onClick={() => setChunkDocId(hit.document_id)}
                >
                  <div className="kb-hit__head">
                    <span className="kb-hit__title">{hit.document_title}</span>
                    <Tag>第 {hit.ordinal + 1} 块</Tag>
                    <Tag color="blue">得分 {hit.score}</Tag>
                  </div>
                  <div className="kb-hit__snippet">{highlight(hit.snippet, terms)}</div>
                </button>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {/* ---- 文档清单 ---- */}
      <section className="kb-section">
        <Typography.Title level={5} className="kb-section__title">
          文档
        </Typography.Title>
        {docList.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="还没有文档——上传一个文件，或直接录入一段正文"
          />
        ) : (
          <div className="kb-docs">
            <div className="kb-docs__head">
              <span className="kb-docs__icon-space" />
              <span className="kb-docs__col-name">标题</span>
              <span className="kb-docs__col-source">来源</span>
              <span className="kb-docs__col-size">大小</span>
              <span className="kb-docs__col-chunks">切片</span>
              <span className="kb-docs__col-actions" />
            </div>
            {docList.map((doc) => (
              <div key={doc.id} className="kb-doc">
                <span className="file-icon file-icon--file" aria-hidden />
                <div className="kb-doc__main">
                  <div className="kb-doc__title">{doc.title}</div>
                  {doc.filename ? (
                    <div className="kb-doc__filename">{doc.filename}</div>
                  ) : null}
                </div>
                <span className="kb-docs__col-source">
                  <Tag color={doc.source === 'UPLOAD' ? 'blue' : 'default'}>
                    {doc.source === 'UPLOAD' ? '上传' : '录入'}
                  </Tag>
                </span>
                <span className="kb-docs__col-size">{formatSize(doc.size_bytes)}</span>
                <span className="kb-docs__col-chunks">{doc.chunk_count}</span>
                <span className="kb-docs__col-actions">
                  <Dropdown menu={{ items: documentMenu(doc) }} trigger={['click']}>
                    <Button type="text" size="small" icon={<MoreOutlined />} />
                  </Dropdown>
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* ---- 新增文档 ---- */}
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
          <Form.Item name="content" label="正文" rules={[{ required: true, message: '请填写正文' }]}>
            <Input.TextArea rows={8} placeholder="粘贴文档正文" />
          </Form.Item>
        </Form>
      </Modal>

      {/* ---- 重命名 ---- */}
      <Modal
        title="重命名知识库"
        open={renaming}
        onCancel={() => setRenaming(false)}
        okText="保存"
        cancelText="取消"
        confirmLoading={updateBase.isPending}
        onOk={async () => {
          const values = await renameForm.validateFields()
          await updateBase.mutateAsync({ name: values.name.trim() })
          message.success('知识库已更新')
          setRenaming(false)
        }}
      >
        <Form form={renameForm} layout="vertical" preserve={false}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: '请填写名称' }]}>
            <Input placeholder="知识库名称" />
          </Form.Item>
        </Form>
      </Modal>

      {/* ---- 切片抽屉 ---- */}
      <Drawer
        title={chunkDoc ? `《${chunkDoc.title}》的切片` : '切片'}
        width={Math.min(720, typeof window === 'undefined' ? 720 : window.innerWidth - 80)}
        open={Boolean(chunkDocId)}
        onClose={() => setChunkDocId(null)}
      >
        {chunks.isLoading ? (
          <EmptyState description="正在取切片…" />
        ) : (chunks.data?.length ?? 0) === 0 ? (
          <EmptyState description="这份文档还没有切片" />
        ) : (
          <div className="kb-chunks">
            {(chunks.data ?? []).map((chunk) => (
              <div key={chunk.id} className="kb-chunk">
                <div className="kb-chunk__head">
                  <Tag color="blue">第 {chunk.ordinal + 1} 块</Tag>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {chunk.char_count} 字
                  </Typography.Text>
                </div>
                <div className="kb-chunk__content">{chunk.content}</div>
              </div>
            ))}
          </div>
        )}
      </Drawer>
    </Page>
  )
}
