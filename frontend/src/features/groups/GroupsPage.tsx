/**
 * 课题组管理。
 *
 * **课题组是授权维度，不是数据边界**——跨组共享要显式授权到项目。
 */

import { PlusOutlined } from '@ant-design/icons'
import { App, Button, Card, Form, Input, Modal, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { Schemas } from '@/api/client'
import {
  addGroupMember,
  removeGroupMember,
  useCreateGroup,
  useGroupMembers,
  useGroups,
} from '@/api/groups'
import { PageHeader } from '@/components/common/PageHeader'

interface CreateForm {
  name: string
  slug?: string
  leader_user_id?: string
}

export function GroupsPage() {
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<CreateForm>()
  const [memberForm] = Form.useForm<{ user_id: string; role: string }>()
  const groups = useGroups()
  const create = useCreateGroup()
  const [detailId, setDetailId] = useState<string | undefined>()
  const members = useGroupMembers(detailId)

  const columns: ColumnsType<Schemas['GroupResponse']> = [
    {
      title: '课题组',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => setDetailId(record.id)}>{value}</a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 160,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '组长',
      dataIndex: 'leader_user_id',
      key: 'leader_user_id',
      width: 140,
      render: (value: string | null | undefined) => (value ? value.slice(0, 8) : '—'),
    },
    {
      title: '组员',
      dataIndex: 'member_count',
      key: 'member_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '项目',
      dataIndex: 'project_count',
      key: 'project_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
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
  ]

  async function handleCreate() {
    const values = await form.validateFields()
    try {
      await create.mutateAsync(values)
      message.success('课题组已创建')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  async function handleAddMember() {
    if (!detailId) {
      return
    }
    const values = await memberForm.validateFields()
    try {
      await addGroupMember(detailId, { user_id: values.user_id, role: values.role })
      message.success('成员已添加')
      memberForm.resetFields()
      await members.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '添加成员失败')
    }
  }

  async function handleRemoveMember(userId: string) {
    if (!detailId) {
      return
    }
    try {
      await removeGroupMember(detailId, userId)
      message.success('成员已移除')
      await members.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '移除成员失败')
    }
  }

  return (
    <>
      <PageHeader
        title="课题组"
        description="课题组是授权维度，不是数据边界——跨组共享要显式授权到项目。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建课题组
          </Button>
        }
      />
      <Card size="small">
        <Table
          rowKey="id"
          loading={groups.isLoading}
          columns={columns}
          dataSource={groups.data?.items ?? []}
          pagination={false}
        />
        {detailId ? (
          <div style={{ marginTop: 20 }}>
            <Typography.Title level={5}>组员</Typography.Title>
            <Table
              size="small"
              rowKey="user_id"
              loading={members.isLoading}
              columns={[
                {
                  title: '成员',
                  dataIndex: 'user_id',
                  key: 'user_id',
                  render: (value: string) => <code>{value}</code>,
                },
                {
                  title: '角色',
                  dataIndex: 'role',
                  key: 'role',
                  width: 140,
                  render: (value: string) => (
                    <Tag color={value === 'LEADER' ? 'blue' : 'default'}>
                      {value === 'LEADER' ? '组长' : '组员'}
                    </Tag>
                  ),
                },
                {
                  title: '操作',
                  key: 'actions',
                  width: 100,
                  render: (_, record) => (
                    <Button
                      type="link"
                      size="small"
                      danger
                      onClick={() => void handleRemoveMember(record.user_id)}
                    >
                      移除
                    </Button>
                  ),
                },
              ]}
              dataSource={members.data ?? []}
              pagination={false}
            />
            <Form
              form={memberForm}
              layout="inline"
              style={{ marginTop: 12 }}
              initialValues={{ role: 'MEMBER' }}
            >
              <Form.Item name="user_id" rules={[{ required: true }]}>
                <Input placeholder="用户 ID" style={{ width: 320 }} />
              </Form.Item>
              <Form.Item name="role">
                <Input placeholder="MEMBER / LEADER" style={{ width: 160 }} />
              </Form.Item>
              <Form.Item>
                <Button onClick={() => void handleAddMember()}>添加成员</Button>
              </Form.Item>
            </Form>
          </div>
        ) : null}
      </Card>
      <Modal
        open={open}
        title="新建课题组"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={create.isPending}
        okText="创建"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="slug" label="标识">
            <Input placeholder="留空由平台生成" />
          </Form.Item>
          <Form.Item name="leader_user_id" label="组长用户 ID">
            <Input />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}
