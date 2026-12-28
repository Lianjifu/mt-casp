/**
 * 作业用量。
 *
 * **按作业查用量**——一个作业可能重试多次，每次尝试都单独记账，
 * 所以这里按 attempt 分组，让人看清"哪次尝试最费机时"。
 */

import { Card, Empty, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo } from 'react'

import type { UsageRecordResponse } from '@/api/common'
import { useUsageRecords } from '@/api/usage'
import { StatCard } from '@/components/common/StatCard'

/** 记账状态 → 展示口径。VOIDED 是冲销，不是没花。 */
const CHARGE_STATUS: Record<string, { label: string; color: string }> = {
  CHARGED: { label: '已计费', color: 'blue' },
  VOIDED: { label: '已冲销', color: 'default' },
  PENDING: { label: '待计费', color: 'gold' },
}

export function JobUsagePanel({ jobId }: { jobId: string }) {
  const records = useUsageRecords({ job_id: jobId, limit: 100 })
  const items = useMemo(() => records.data?.items ?? [], [records.data])

  const totals = useMemo(
    () =>
      items.reduce(
        (acc, item) => ({
          coreHours: acc.coreHours + item.core_hours,
          gpuHours: acc.gpuHours + item.gpu_hours,
          memGbHours: acc.memGbHours + item.mem_gb_hours,
          seconds: acc.seconds + item.duration_seconds,
        }),
        { coreHours: 0, gpuHours: 0, memGbHours: 0, seconds: 0 },
      ),
    [items],
  )

  const columns: ColumnsType<UsageRecordResponse> = [
    {
      title: '尝试',
      dataIndex: 'attempt_id',
      key: 'attempt_id',
      width: 110,
      render: (value: string) => (
        <Typography.Text code style={{ fontSize: 11 }}>
          {value ? `${value.slice(0, 8)}…` : '—'}
        </Typography.Text>
      ),
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 120,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '外部引用',
      dataIndex: 'external_ref',
      key: 'external_ref',
      width: 110,
      render: (value: string) => <span className="tabular">{value || '—'}</span>,
    },
    {
      title: 'CPU',
      dataIndex: 'cpu_cores',
      key: 'cpu_cores',
      width: 80,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: 'GPU',
      dataIndex: 'gpu_count',
      key: 'gpu_count',
      width: 80,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '时长',
      dataIndex: 'duration_seconds',
      key: 'duration_seconds',
      width: 100,
      align: 'right',
      render: (value: number) => (
        <span className="tabular">{value > 0 ? `${Math.round(value)} 秒` : '—'}</span>
      ),
    },
    {
      title: '核时',
      dataIndex: 'core_hours',
      key: 'core_hours',
      width: 100,
      align: 'right',
      render: (value: number) => <span className="tabular">{value.toFixed(3)}</span>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string) => (
        <Tag color={CHARGE_STATUS[value]?.color ?? 'default'}>
          {CHARGE_STATUS[value]?.label ?? value}
        </Tag>
      ),
    },
    {
      title: '记账时间',
      dataIndex: 'recorded_at',
      key: 'recorded_at',
      width: 170,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
  ]

  if (items.length === 0) {
    return (
      <Card className="app-card">
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            records.isLoading
              ? '加载中…'
              : '这个作业还没有记账——调度器上报记账后会出现在这里'
          }
        />
      </Card>
    )
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Space size={12} wrap>
        <StatCard title="核时" value={totals.coreHours} precision={3} suffix="h" />
        <StatCard title="卡时" value={totals.gpuHours} precision={3} suffix="h" />
        <StatCard title="内存" value={totals.memGbHours} precision={3} suffix="GB·h" />
        <StatCard title="执行时长" value={Math.round(totals.seconds)} suffix="秒" />
      </Space>
      <Card size="small" className="app-card" title="记账明细">
        <Table
          size="small"
          rowKey="id"
          loading={records.isLoading}
          columns={columns}
          dataSource={items}
          pagination={false}
        />
      </Card>
    </Space>
  )
}
