/**
 * 批次列表。
 *
 * **批次不是新的一等资源**——它只是把一批同参数的任务分组管理，
 * 所以这里只展示汇总与入口。
 */

import { PlusOutlined } from '@ant-design/icons'
import { Button, Card, Select, Space, Table } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { BatchResponse } from '@/api/common'
import { useBatches } from '@/api/batches'
import { useProjects } from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { PageHeader } from '@/components/common/PageHeader'
import { StatusTag } from '@/components/common/StatusTag'
import { useAuthStore } from '@/store/auth'

export function BatchListPage() {
  const navigate = useNavigate()
  const [projectId, setProjectId] = useState<string | undefined>()
  const projects = useProjects()
  const batches = useBatches({ project_id: projectId })
  const capabilities = useAuthStore((state) => state.capabilities)

  const columns: ColumnsType<BatchResponse> = [
    {
      title: '批次名',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => navigate(`/batches/${record.id}`)}>{value}</a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => <StatusTag status={value} kind="batch" />,
    },
    {
      title: '总数',
      dataIndex: 'total_count',
      key: 'total_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '成功',
      dataIndex: 'success_count',
      key: 'success_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '失败',
      dataIndex: 'failed_count',
      key: 'failed_count',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '并发上限',
      dataIndex: 'max_concurrency',
      key: 'max_concurrency',
      width: 100,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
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

  return (
    <Card>
      <PageHeader
        title="批量计算"
        description="同一套模板跑多组参数；每个分片都是一个普通任务。"
        extra={
          capabilities.includes('batch.create') ? (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/batches/new')}>
              新建批次
            </Button>
          ) : null
        }
      />
      <Space style={{ marginBottom: 16 }}>
        <Select
          allowClear
          placeholder="全部项目"
          style={{ minWidth: 200 }}
          value={projectId}
          onChange={setProjectId}
          options={(projects.data?.items ?? []).map((project) => ({
            value: project.id,
            label: project.name,
          }))}
        />
        {projectId ? (
          <Button type="link" onClick={() => setProjectId(undefined)}>
            清除筛选
          </Button>
        ) : null}
      </Space>
      <Table
        rowKey="id"
        loading={batches.isLoading}
        columns={columns}
        dataSource={batches.data?.items ?? []}
        pagination={false}
        locale={{
          emptyText: (
            <EmptyState
              filtered={Boolean(projectId)}
              onClearFilters={() => setProjectId(undefined)}
            />
          ),
        }}
      />
    </Card>
  )
}
