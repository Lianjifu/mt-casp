/**
 * 项目列表。
 *
 * **列表只显示用户有权限的项目**——后端已按可见项目过滤，
 * 前端不做二次过滤。
 */

import { PlusOutlined } from '@ant-design/icons'
import { App, Button, Card, Form, Input, Modal, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { ProjectResponse } from '@/api/common'
import { useCreateProject, useProjects } from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { PageHeader } from '@/components/common/PageHeader'
import { useAuthStore } from '@/store/auth'

interface CreateForm {
  name: string
  slug?: string
  description?: string
}

export function ProjectListPage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [form] = Form.useForm<CreateForm>()
  const [open, setOpen] = useState(false)
  const projects = useProjects()
  const create = useCreateProject()
  const capabilities = useAuthStore((state) => state.capabilities)

  const columns: ColumnsType<ProjectResponse> = [
    {
      title: '项目名',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => navigate(`/projects/${record.id}`)}>{value}</a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 160,
      render: (value: string | null) => (
        <Tag>{value ?? '—'}</Tag>
      ),
    },
    {
      title: '描述',
      dataIndex: 'description',
      key: 'description',
      render: (value: string | null) => value ?? '—',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => <Tag color={value === 'ACTIVE' ? 'green' : 'default'}>{value}</Tag>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
  ]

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
    <Card>
      <PageHeader
        title="项目"
        description="项目是数据与权限的边界——任务、文件与用量都挂在项目下。"
        extra={
          capabilities.includes('project.write') ? (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
              新建项目
            </Button>
          ) : null
        }
      />
      <Table
        rowKey="id"
        loading={projects.isLoading}
        columns={columns}
        dataSource={projects.data?.items ?? []}
        pagination={false}
        locale={{ emptyText: <EmptyState description="还没有项目" /> }}
      />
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
        <Space />
      </Modal>
    </Card>
  )
}
