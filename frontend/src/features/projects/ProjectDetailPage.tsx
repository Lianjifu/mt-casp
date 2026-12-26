/** 项目详情：基本信息、成员、跨组共享。 */

import { EditOutlined } from '@ant-design/icons'
import { App, Button, Card, Descriptions, Form, Input, Modal, Space, Tabs, Tag } from 'antd'
import { useState } from 'react'
import { useParams } from 'react-router-dom'

import { useProject, useUpdateProject } from '@/api/projects'
import { PageHeader } from '@/components/common/PageHeader'
import { ProjectMembersPanel } from './ProjectMembersPanel'
import { ProjectSharePanel } from './ProjectSharePanel'

interface EditForm {
  name: string
  description?: string
  version: number
}

export function ProjectDetailPage() {
  const { projectId = '' } = useParams()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<EditForm>()
  const project = useProject(projectId)
  const update = useUpdateProject(projectId)

  if (!project.data) {
    return <PageHeader title="项目详情" description="加载中或没有访问权限。" />
  }

  const record = project.data

  async function handleSave() {
    const values = await form.validateFields()
    try {
      await update.mutateAsync({ version: record.version, name: values.name, description: values.description })
      message.success('已保存')
      setOpen(false)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '保存失败')
    }
  }

  return (
    <>
      <PageHeader
        title={record.name}
        description={record.description ?? '项目详情'}
        extra={
          <Button
            icon={<EditOutlined />}
            onClick={() => {
              form.setFieldsValue({
                name: record.name,
                description: record.description ?? undefined,
                version: record.version,
              })
              setOpen(true)
            }}
          >
            编辑
          </Button>
        }
      />
      <Card>
        <Descriptions size="small" column={3} bordered style={{ marginBottom: 16 }}>
          <Descriptions.Item label="标识">{record.slug ?? '—'}</Descriptions.Item>
          <Descriptions.Item label="状态">
            <Tag color={record.status === 'ACTIVE' ? 'green' : 'default'}>{record.status}</Tag>
          </Descriptions.Item>
          <Descriptions.Item label="所属课题组">
            {record.group_id ? record.group_id.slice(0, 8) : '—'}
          </Descriptions.Item>
          <Descriptions.Item label="创建时间">
            {record.created_at ? new Date(record.created_at).toLocaleString('zh-CN') : '—'}
          </Descriptions.Item>
          <Descriptions.Item label="拥有者">
            {record.owner_user_id ? record.owner_user_id.slice(0, 8) : '—'}
          </Descriptions.Item>
          <Descriptions.Item label="版本">{record.version}</Descriptions.Item>
        </Descriptions>
        <Tabs
          items={[
            {
              key: 'members',
              label: '成员',
              children: <ProjectMembersPanel projectId={record.id} />,
            },
            {
              key: 'shares',
              label: '共享访问',
              children: <ProjectSharePanel projectId={record.id} />,
            },
          ]}
        />
      </Card>
      <Modal
        open={open}
        title="编辑项目"
        onCancel={() => setOpen(false)}
        onOk={() => void handleSave()}
        confirmLoading={update.isPending}
        okText="保存"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="项目名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="version" hidden>
            <Input />
          </Form.Item>
        </Form>
        <Space />
      </Modal>
    </>
  )
}
