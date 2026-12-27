/**
 * 工作流列表。
 *
 * **工作流不是新的一等资源**——每一步都是普通任务。
 * 这里展示的是"这次编排跑得怎么样"，不是步骤的细节。
 */

import { PlusOutlined } from '@ant-design/icons'
import { Button, Card, Col, Row, Select, Space, Tag, Typography } from 'antd'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useProjects } from '@/api/projects'
import { useWorkflows } from '@/api/workflows'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'

export function WorkflowListPage() {
  const navigate = useNavigate()
  const [projectId, setProjectId] = useState<string | undefined>()
  const projects = useProjects()
  const workflows = useWorkflows({ project_id: projectId, limit: 50 })

  const items = useMemo(() => workflows.data?.items ?? [], [workflows.data])

  const totals = useMemo(() => {
    const running = items.filter((item) => item.status === 'RUNNING').length
    const done = items.filter((item) => item.status === 'SUCCEEDED').length
    const failed = items.filter((item) => item.status === 'FAILED').length
    const steps = items.reduce((sum, item) => sum + (item.steps?.length ?? 0), 0)
    return { running, done, failed, steps }
  }, [items])

  const projectName = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  return (
    <Page
      title="工作流引擎"
      description="把多个模板串成有依赖的流水线；每一步都是普通任务，走同一套调度与计量。"
      actions={
        <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/workflows/new')}>
          新建工作流
        </Button>
      }
      filters={
        <>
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
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <StatCard title="工作流" value={items.length} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard title="运行中" value={totals.running} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard title="已完成" value={totals.done} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard title="失败" value={totals.failed} suffix="个" />
        </Col>
      </Row>

      {items.length === 0 && !workflows.isLoading ? (
        <Card>
          <EmptyState
            filtered={Boolean(projectId)}
            onClearFilters={() => setProjectId(undefined)}
            description="还没有工作流——新建一个把模板串起来"
          />
        </Card>
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {items.map((workflow) => (
            <Card
              key={workflow.id}
              size="small"
              hoverable
              className="app-card"
              onClick={() => navigate(`/workflows/${workflow.id}`)}
            >
              <Row align="middle" gutter={[16, 12]}>
                <Col span={10}>
                  <Space direction="vertical" size={2}>
                    <Typography.Text strong>{workflow.name ?? '未命名工作流'}</Typography.Text>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {projectName.get(workflow.project_id) ?? '—'} · 定义 v
                      {workflow.definition_version ?? 1}
                    </Typography.Text>
                  </Space>
                </Col>
                <Col span={4}>
                  <Space size={4} wrap>
                    <Tag>{workflow.steps?.length ?? 0} 步</Tag>
                    {Object.entries(workflow.status_distribution ?? {}).map(([status, count]) => (
                      <Tag key={status} color={status === 'SUCCEEDED' ? 'green' : undefined}>
                        {status} {count}
                      </Tag>
                    ))}
                  </Space>
                </Col>
                <Col span={6}>
                  <Space style={{ width: '100%', justifyContent: 'flex-end' }}>
                    <StatusTag status={workflow.status} />
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {workflow.created_at
                        ? new Date(workflow.created_at).toLocaleString('zh-CN')
                        : '—'}
                    </Typography.Text>
                  </Space>
                </Col>
              </Row>
            </Card>
          ))}
          <LoadMore
            hasMore={Boolean(workflows.data?.next_cursor)}
            count={items.length}
            onLoadMore={() => void workflows.refetch()}
          />
        </Space>
      )}
    </Page>
  )
}
