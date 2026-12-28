/**
 * 知识库列表。
 *
 * **知识库是租户级的资料库**——不属于某个课题，
 * 因为同一份材料常常被多个课题引用。
 *
 * **用卡片而不是表格**：资料库通常只有几个，用户找的是"哪个库装了什么"，
 * 不是"哪一列是什么"。一张带封面的卡片一眼就分得清。
 *
 * **封面色按标识定**——同一个库每次进来颜色都一样，
 * 扫一眼就知道自己在哪个库里。
 */

import {
  BookOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  InboxOutlined,
  MoreOutlined,
  PlusOutlined,
  SearchOutlined,
} from '@ant-design/icons'
import { App, Button, Dropdown, Empty, Form, Input, Modal, Space, Tag, Typography } from 'antd'
import type { MenuProps } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { KnowledgeBase } from '@/api/knowledge'
import {
  useCreateKnowledgeBase,
  useDeleteKnowledgeBase,
  useUpdateAnyKnowledgeBase,
} from '@/api/knowledge'
import { useCursorPage } from '@/api/useCursorPage'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { coverOf } from './kbCover'

interface BaseForm {
  name: string
  slug?: string
  description?: string
}

/** 封面色板。**同一套色里挑，不给每个库单独配色**——散了就乱。 */

export function KnowledgeBaseListPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState<KnowledgeBase | null>(null)
  const [keyword, setKeyword] = useState('')
  const [query, setQuery] = useState('')
  const [form] = Form.useForm<BaseForm>()
  const create = useCreateKnowledgeBase()
  const update = useUpdateAnyKnowledgeBase()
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

  function openEdit(base: KnowledgeBase) {
    form.setFieldsValue({
      name: base.name,
      slug: base.slug,
      description: base.description ?? '',
    })
    setEditing(base)
    setOpen(true)
  }

  function menuOf(base: KnowledgeBase): MenuProps['items'] {
    return [
      {
        key: 'open',
        icon: <BookOutlined />,
        label: '进入',
        onClick: () => navigate(`/knowledge/${base.id}`),
      },
      {
        key: 'edit',
        icon: <EditOutlined />,
        label: '编辑',
        onClick: () => openEdit(base),
      },
      {
        key: 'status',
        icon: <InboxOutlined />,
        label: base.status === 'ARCHIVED' ? '启用' : '归档',
        onClick: async () => {
          await update.mutateAsync({
            kbId: base.id,
            payload: { status: base.status === 'ARCHIVED' ? 'ACTIVE' : 'ARCHIVED' },
          })
          message.success(base.status === 'ARCHIVED' ? '已启用' : '已归档')
          // **列表不走 react-query**——`useCursorPage` 自己攒数据，
          // 改完得手动重载，否则界面还是旧的
          page.reset()
        },
      },
      { type: 'divider' },
      {
        key: 'delete',
        icon: <DeleteOutlined />,
        danger: true,
        label: '删除',
        onClick: async () => {
          await remove.mutateAsync(base.id)
          message.success('知识库已删除')
          page.reset()
        },
      },
    ]
  }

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
            setEditing(null)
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
      <div className="kb-stats">
        <StatCard title="知识库" value={stats.bases} suffix="个" icon={<BookOutlined />} />
        <StatCard title="文档" value={stats.documents} suffix="篇" icon={<FileTextOutlined />} />
        <StatCard title="已归档" value={stats.archived} suffix="个" />
      </div>

      {items.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            query ? `没有匹配「${query}」的知识库` : '还没有知识库——建一个，把常用的资料沉淀进去'
          }
        />
      ) : (
        <div className="kb-grid">
          {items.map((base) => (
            <div key={base.id} className="kb-card">
              <div className="kb-card__cover" style={{ background: coverOf(base.slug) }}>
                <BookOutlined className="kb-card__cover-icon" />
                <span className="kb-card__menu">
                  <Dropdown menu={{ items: menuOf(base) }} trigger={['click']}>
                    <Button
                      type="text"
                      size="small"
                      icon={<MoreOutlined />}
                      className="kb-card__menu-button"
                    />
                  </Dropdown>
                </span>
              </div>
              <div className="kb-card__body">
                <div
                  className="kb-card__title"
                  role="button"
                  tabIndex={0}
                  onClick={() => navigate(`/knowledge/${base.id}`)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      navigate(`/knowledge/${base.id}`)
                    }
                  }}
                >
                  {base.name}
                </div>
                <div className="kb-card__desc">{base.description || '还没有描述'}</div>
                <div className="kb-card__meta">
                  <Space size={6} wrap>
                    <Tag>{base.slug}</Tag>
                    {base.status === 'ARCHIVED' ? <Tag color="default">已归档</Tag> : null}
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {base.document_count ?? 0} 篇文档
                    </Typography.Text>
                  </Space>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      <LoadMore
        hasMore={page.hasMore}
        loading={page.loadingMore}
        count={items.length}
        unit="个"
        onLoadMore={page.loadMore}
      />

      <Modal
        title={editing ? '编辑知识库' : '新建知识库'}
        open={open}
        onCancel={() => setOpen(false)}
        okText={editing ? '保存' : '创建'}
        cancelText="取消"
        confirmLoading={create.isPending || update.isPending}
        onOk={async () => {
          const values = await form.validateFields()
          if (editing) {
            // **标识不给改**——它已经出现在对象键与文档路径里，
            // 改了会让老文档对不上
            await update.mutateAsync({
              kbId: editing.id,
              payload: { name: values.name, description: values.description },
            })
            message.success('知识库已更新')
            page.reset()
          } else {
            await create.mutateAsync({
              name: values.name,
              slug: values.slug || undefined,
              description: values.description || undefined,
            })
            message.success('知识库已创建')
            page.reset()
          }
          setOpen(false)
          setEditing(null)
        }}
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: '请填写名称' }]}>
            <Input placeholder="例如：第一性原理参数手册" />
          </Form.Item>
          <Form.Item
            name="slug"
            label="标识"
            extra={
              editing
                ? '标识建好后不能改——它已经用在文档路径里'
                : '留空则由名称自动生成；只能是小写字母、数字与连字符'
            }
          >
            <Input placeholder="例如：dft-parameters" disabled={Boolean(editing)} />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} placeholder="这个知识库放什么" />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
