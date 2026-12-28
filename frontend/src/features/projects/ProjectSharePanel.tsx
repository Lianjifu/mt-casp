/**
 * 跨课题组共享面板。
 *
 * **共享只授到项目粒度**——不授作业、不授文件，
 * 授权的是"这个课题组能看见这个项目"。
 */

import { App, Button, Popconfirm, Select, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { Schemas } from '@/api/client'
import { useGroups } from '@/api/groups'
import {
  useProjectShares,
  useRevokeProjectShare,
  useShareProject,
} from '@/api/projects'
import { useAuthStore } from '@/store/auth'

const PERMISSIONS = [
  { value: 'READ', label: '只读' },
  { value: 'WRITE', label: '可写' },
]

export function ProjectSharePanel({ projectId }: { projectId: string }) {
  const { message } = App.useApp()
  const shares = useProjectShares(projectId)
  const groups = useGroups()
  const share = useShareProject(projectId)
  const revoke = useRevokeProjectShare(projectId)
  const capabilities = useAuthStore((state) => state.capabilities)
  const [groupId, setGroupId] = useState<string | undefined>()
  const [permission, setPermission] = useState<string>('READ')

  const canManage = capabilities.includes('project.write') || capabilities.includes('group.manage')
  const groupName = (id: string) =>
    (groups.data?.items ?? []).find((group) => group.id === id)?.name ?? id.slice(0, 8)

  const columns: ColumnsType<Schemas['ProjectShareResponse']> = [
    {
      title: '课题组',
      dataIndex: 'group_id',
      key: 'group_id',
      render: (value: string) => groupName(value),
    },
    {
      title: '权限',
      dataIndex: 'permission',
      key: 'permission',
      width: 110,
      render: (value: string) => (
        <Tag color={value === 'WRITE' ? 'orange' : 'blue'}>
          {value === 'WRITE' ? '可写' : '只读'}
        </Tag>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 100,
      render: (_, record) =>
        canManage ? (
          <Popconfirm
            title="撤销共享？"
            okText="撤销"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() =>
              revoke.mutate(record.group_id, {
                onSuccess: () => message.success('已撤销共享'),
                onError: (error) =>
                  message.error(error instanceof Error ? error.message : '撤销失败'),
              })
            }
          >
            <Button type="link" size="small" danger>
              撤销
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
            placeholder="选择课题组"
            style={{ minWidth: 220 }}
            value={groupId}
            onChange={setGroupId}
            options={(groups.data?.items ?? []).map((group) => ({
              value: group.id,
              label: group.name,
            }))}
          />
          <Select
            value={permission}
            style={{ width: 120 }}
            onChange={setPermission}
            options={PERMISSIONS}
          />
          <Button
            type="primary"
            disabled={!groupId}
            loading={share.isPending}
            onClick={() =>
              share.mutate(
                { group_id: groupId as string, permission },
                {
                  onSuccess: () => {
                    message.success('已授权')
                    setGroupId(undefined)
                  },
                  onError: (error) =>
                    message.error(error instanceof Error ? error.message : '授权失败'),
                },
              )
            }
          >
            授权
          </Button>
        </Space>
      ) : null}
      <Table
        size="small"
        rowKey="group_id"
        loading={shares.isLoading}
        columns={columns}
        dataSource={shares.data ?? []}
        pagination={false}
      />
    </div>
  )
}
