/** 项目成员管理面板。 */

import { App, Button, Popconfirm, Select, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { Schemas } from '@/api/client'
import { useAddProjectMember, useProjectMembers, useRemoveProjectMember } from '@/api/projects'
import { useAuthStore } from '@/store/auth'

const PROJECT_ROLES = ['PROJECT_ADMIN', 'PROJECT_RESEARCHER', 'PROJECT_VIEWER'] as const

const ROLE_LABEL: Record<string, string> = {
  PROJECT_ADMIN: '项目管理员',
  PROJECT_RESEARCHER: '研究者',
  PROJECT_VIEWER: '只读',
}

export function ProjectMembersPanel({ projectId }: { projectId: string }) {
  const { message } = App.useApp()
  const members = useProjectMembers(projectId)
  const addMember = useAddProjectMember(projectId)
  const removeMember = useRemoveProjectMember(projectId)
  const capabilities = useAuthStore((state) => state.capabilities)
  const [userId, setUserId] = useState<string | undefined>()
  const [role, setRole] = useState<string>('PROJECT_RESEARCHER')

  const canManage = capabilities.includes('project.manage_members')

  const columns: ColumnsType<Schemas['ProjectMemberResponse']> = [
    {
      title: '用户 ID',
      dataIndex: 'user_id',
      key: 'user_id',
      render: (value: string) => <code>{value.slice(0, 8)}</code>,
    },
    {
      title: '角色',
      dataIndex: 'role',
      key: 'role',
      width: 140,
      render: (value: string) => <Tag color="blue">{ROLE_LABEL[value] ?? value}</Tag>,
    },
    {
      title: '操作',
      key: 'actions',
      width: 100,
      render: (_, record) =>
        canManage ? (
          <Popconfirm
            title="移除该成员？"
            okText="移除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() =>
              removeMember.mutate(record.user_id, {
                onSuccess: () => message.success('已移除成员'),
                onError: (error) =>
                  message.error(error instanceof Error ? error.message : '移除失败'),
              })
            }
          >
            <Button type="link" size="small" danger>
              移除
            </Button>
          </Popconfirm>
        ) : null,
    },
  ]

  return (
    <div>
      {canManage ? (
        <Space style={{ marginBottom: 12 }}>
          <Select
            showSearch
            placeholder="用户 ID"
            style={{ minWidth: 260 }}
            value={userId}
            onChange={setUserId}
            options={(members.data ?? []).map((member) => ({
              value: member.user_id,
              label: member.user_id.slice(0, 8),
            }))}
            notFoundContent="先在上方输入用户 ID"
          />
          <Select
            value={role}
            style={{ width: 150 }}
            onChange={setRole}
            options={PROJECT_ROLES.map((item) => ({ value: item, label: ROLE_LABEL[item] }))}
          />
          <Button
            type="primary"
            disabled={!userId}
            loading={addMember.isPending}
            onClick={() =>
              addMember.mutate(
                { user_id: userId as string, role },
                {
                  onSuccess: () => {
                    message.success('已添加成员')
                    setUserId(undefined)
                  },
                  onError: (error) =>
                    message.error(error instanceof Error ? error.message : '添加失败'),
                },
              )
            }
          >
            添加成员
          </Button>
        </Space>
      ) : null}
      <Table
        size="small"
        rowKey="user_id"
        loading={members.isLoading}
        columns={columns}
        dataSource={members.data ?? []}
        pagination={false}
      />
    </div>
  )
}
