/**
 * 历史 Attempt。
 *
 * **后端没有单独的尝试列表接口**——这里从产物与解析结果里按 attempt_id 聚合，
 * 数据不足就说清楚，不编造。
 */

import { Card, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'

import type { JobResponse } from '@/api/common'
import { useArtifacts } from '@/api/files'
import { useJobResults } from '@/api/jobs'
import { failureCategoryLabel } from '@/constants/status'

interface AttemptRow {
  attemptId: string
  artifacts: number
  result: string
  createdAt: string
}

export function AttemptsPanel({ job }: { job: JobResponse }) {
  const artifacts = useArtifacts({ job_id: job.id, limit: 200 })
  const results = useJobResults(job.id)

  const byAttempt = new Map<string, AttemptRow>()

  for (const artifact of artifacts.data?.items ?? []) {
    if (!artifact.attempt_id) {
      continue
    }
    const existing = byAttempt.get(artifact.attempt_id)
    if (existing) {
      existing.artifacts += 1
    } else {
      byAttempt.set(artifact.attempt_id, {
        attemptId: artifact.attempt_id,
        artifacts: 1,
        result: '—',
        createdAt: artifact.created_at ?? '',
      })
    }
  }

  for (const summary of results.data ?? []) {
    const existing = byAttempt.get(summary.attempt_id)
    if (existing) {
      existing.result = summary.computation_status
    } else {
      byAttempt.set(summary.attempt_id, {
        attemptId: summary.attempt_id,
        artifacts: 0,
        result: summary.computation_status,
        createdAt: summary.created_at ?? '',
      })
    }
  }

  const data = [...byAttempt.values()].sort((a, b) => a.attemptId.localeCompare(b.attemptId))

  const columns: ColumnsType<AttemptRow> = [
    {
      title: '尝试',
      dataIndex: 'attemptId',
      key: 'attemptId',
      render: (value: string) => <Typography.Text code>{value.slice(0, 8)}</Typography.Text>,
    },
    {
      title: '产物数',
      dataIndex: 'artifacts',
      key: 'artifacts',
      width: 100,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '判定',
      dataIndex: 'result',
      key: 'result',
      width: 140,
      render: (value: string) =>
        value === 'CONVERGED' ? (
          <Tag color="success">已收敛</Tag>
        ) : value === 'NOT_CONVERGED' ? (
          <Tag color="warning">未收敛</Tag>
        ) : value === 'INVALID' ? (
          <Tag color="error">无效</Tag>
        ) : value === '—' ? (
          '—'
        ) : (
          <Tag>{value}</Tag>
        ),
    },
    {
      title: '创建时间',
      dataIndex: 'createdAt',
      key: 'createdAt',
      render: (value: string) => (value ? new Date(value).toLocaleString('zh-CN') : '—'),
    },
  ]

  return (
    <Card className="app-card">
      <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
        后端暂未提供尝试列表接口，这里按产物与解析结果里记录的尝试标识聚合；
        失败类别在任务概览的失败信息里查看（{failureCategoryLabel('UNKNOWN')}类别以平台记录为准）。
      </Typography.Paragraph>
      <Table
        size="small"
        rowKey="attemptId"
        loading={artifacts.isLoading || results.isLoading}
        columns={columns}
        dataSource={data}
        pagination={false}
      />
    </Card>
  )
}
