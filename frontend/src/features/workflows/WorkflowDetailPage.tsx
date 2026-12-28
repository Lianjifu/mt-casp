/**
 * 工作流详情：步骤与依赖。
 *
 * **依赖画成图**——步骤之间谁等谁，一眼看得出。
 * 上游产物映射到下游输入的规则也列在这里，
 * 因为"为什么这一步没跑起来"通常就是映射对不上。
 */

import { ArrowRightOutlined, LinkOutlined } from '@ant-design/icons'
import { Card, Col, Descriptions, Empty, Row, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { useWorkflow, useWorkflowSteps } from '@/api/workflows'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatusTag } from '@/components/common/StatusTag'
import type { WorkflowStepResponse } from '@/api/workflows'

/** 步骤状态 → 卡片样式。 */
function stepClass(status: string): string {
  if (status === 'SUCCEEDED') return 'step-node step-node--done'
  if (status === 'FAILED') return 'step-node step-node--failed'
  if (status === 'RUNNING' || status === 'SUBMITTED') return 'step-node step-node--running'
  return 'step-node'
}

/**
 * 步骤状态 → 中文。
 *
 * **步骤状态与作业状态是两套枚举**——作业状态标签不能直接套，
 * 否则会出现"PENDING"这种没翻译的英文。
 */
const STEP_STATUS_LABEL: Record<string, string> = {
  PENDING: '等待上游',
  RUNNING: '运行中',
  SUBMITTED: '已提交',
  SUCCEEDED: '已完成',
  FAILED: '失败',
  CANCELLED: '已取消',
}

export function WorkflowDetailPage() {
  const { workflowId = '' } = useParams()
  const navigate = useNavigate()
  const workflow = useWorkflow(workflowId)
  const stepsQuery = useWorkflowSteps(workflowId)

  const steps = useMemo(
    () => stepsQuery.data ?? workflow.data?.steps ?? [],
    [stepsQuery.data, workflow.data],
  )

  const columns: ColumnsType<WorkflowStepResponse> = [
    {
      title: '步骤',
      dataIndex: 'step_index',
      key: 'step_index',
      width: 80,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 130,
      render: (value: string) => (
        <Tag
          color={
            value === 'SUCCEEDED'
              ? 'success'
              : value === 'FAILED'
                ? 'error'
                : value === 'RUNNING' || value === 'SUBMITTED'
                  ? 'processing'
                  : 'default'
          }
        >
          {STEP_STATUS_LABEL[value] ?? value}
        </Tag>
      ),
    },
    {
      title: '依赖',
      dataIndex: 'depends_on',
      key: 'depends_on',
      width: 140,
      render: (value: number[] | undefined) =>
        value && value.length > 0 ? (
          <Space size={4} wrap>
            {value.map((dep) => (
              <Tag key={dep} icon={<LinkOutlined />}>
                步骤 {dep}
              </Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary">无</Typography.Text>
        ),
    },
    {
      title: '作业',
      dataIndex: 'job_id',
      key: 'job_id',
      render: (value: string | null) =>
        value ? (
          <a onClick={() => navigate(`/jobs/${value}`)}>{value.slice(0, 8)}</a>
        ) : (
          <Typography.Text type="secondary">未启动</Typography.Text>
        ),
    },
    {
      title: '错误',
      dataIndex: 'error_message',
      key: 'error_message',
      render: (value: string | null) =>
        value ? (
          <Typography.Text type="danger" style={{ fontSize: 12 }}>
            {value}
          </Typography.Text>
        ) : (
          '—'
        ),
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

  /** 依赖图——按依赖深度分层。 */
  const layers = useMemo(() => {
    const byIndex = new Map(steps.map((step) => [step.step_index, step]))
    const depth = new Map<number, number>()
    const compute = (index: number, seen: Set<number>): number => {
      if (depth.has(index)) return depth.get(index) ?? 0
      if (seen.has(index)) return 0
      seen.add(index)
      const step = byIndex.get(index)
      const deps = step?.depends_on ?? []
      const value = deps.length === 0 ? 0 : Math.max(...deps.map((d) => compute(d, seen) + 1))
      depth.set(index, value)
      return value
    }
    for (const step of steps) {
      compute(step.step_index, new Set())
    }
    const grouped = new Map<number, WorkflowStepResponse[]>()
    for (const step of steps) {
      const level = depth.get(step.step_index) ?? 0
      const list = grouped.get(level) ?? []
      list.push(step)
      grouped.set(level, list)
    }
    return [...grouped.entries()].sort((a, b) => a[0] - b[0])
  }, [steps])

  if (workflow.isLoading) {
    return <Page title="工作流详情" description="加载中…" />
  }

  if (workflow.error || !workflow.data) {
    return (
      <Page title="工作流详情" description="工作流不存在，或你没有访问权限。" />
    )
  }

  const record = workflow.data

  return (
    <Page
      title={record.name ?? '未命名工作流'}
      description={
        <Space size={8} wrap>
          <StatusTag status={record.status} />
          <span>定义 v{record.definition_version ?? 1}</span>
          <span>· {steps.length} 步</span>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={16}>
          <Card size="small" title="依赖图" className="app-card">
            {layers.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有步骤" />
            ) : (
              <Space direction="vertical" size="small" style={{ width: '100%' }}>
                {layers.map(([level, group], index) => (
                  <div key={level}>
                    {index > 0 ? (
                      <div style={{ padding: '4px 0' }}>
                        <ArrowRightOutlined
                          style={{
                            color: 'var(--text-tertiary)',
                            transform: 'rotate(90deg)',
                          }}
                        />
                      </div>
                    ) : null}
                    <Row gutter={[12, 12]}>
                      {group.map((step) => (
                        <Col key={step.step_index} xs={24} sm={12} lg={8}>
                          <div className={stepClass(step.status)}>
                            <Space direction="vertical" size={2} style={{ width: '100%' }}>
                              <Space size={6}>
                                <Typography.Text strong>步骤 {step.step_index}</Typography.Text>
                                <Tag
                                  color={
                                    step.status === 'SUCCEEDED'
                                      ? 'success'
                                      : step.status === 'FAILED'
                                        ? 'error'
                                        : step.status === 'RUNNING' || step.status === 'SUBMITTED'
                                          ? 'processing'
                                          : 'default'
                                  }
                                >
                                  {STEP_STATUS_LABEL[step.status] ?? step.status}
                                </Tag>
                              </Space>
                              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                                模板 {step.template_version_id.slice(0, 8)}
                              </Typography.Text>
                              {step.depends_on && step.depends_on.length > 0 ? (
                                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                                  依赖步骤 {step.depends_on.join('、')}
                                </Typography.Text>
                              ) : null}
                            </Space>
                          </div>
                        </Col>
                      ))}
                    </Row>
                  </div>
                ))}
              </Space>
            )}
          </Card>
        </Col>
        <Col span={8}>
          <Card size="small" title="基本信息" className="app-card">
            <Descriptions size="small" column={1}>
              <Descriptions.Item label="工作流 ID">{record.id}</Descriptions.Item>
              <Descriptions.Item label="项目">{record.project_id.slice(0, 8)}</Descriptions.Item>
              <Descriptions.Item label="步骤数">{steps.length}</Descriptions.Item>
              <Descriptions.Item label="创建时间">
                {record.created_at ? new Date(record.created_at).toLocaleString('zh-CN') : '—'}
              </Descriptions.Item>
            </Descriptions>
          </Card>
        </Col>
      </Row>

      <Card size="small" title="步骤" className="app-card">
        <Table
          size="small"
          rowKey="step_index"
          loading={stepsQuery.isLoading}
          columns={columns}
          dataSource={steps}
          pagination={false}
          locale={{ emptyText: <EmptyState description="还没有步骤" /> }}
        />
      </Card>
    </Page>
  )
}
