/**
 * 批次详情。
 *
 * **五个计数卡 + 进度条**是这一页的主干——用户要看的是"跑到哪了、失败在哪"。
 *
 * **分片用游标分页**——一个批次可能有几百个分片，
 * 后端给的是不透明游标，客户端翻页翻不到最后一个分片。
 */

import { DownloadOutlined, ReloadOutlined, StopOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { App, Button, Card, Col, Popconfirm, Progress, Row, Select, Space, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import {
  exportBatch,
  fetchBatchResults,
  useBatch,
  useBatchSummary,
  useCancelBatch,
  useRetryFailedBatchJobs,
} from '@/api/batches'
import { queryKeys } from '@/api/common'
import type { Schemas } from '@/api/client'
import { useCursorPage } from '@/api/useCursorPage'
import { PieChart } from '@/components/charts/UsageChart'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { failureCategoryLabel, jobStatusMeta } from '@/constants/status'
import { JOB_STATUSES, type JobStatus } from '@/types'

/** 分片表的快捷筛选——**失败与运行中是最常问的两个**。 */
const SHARD_QUICK_FILTERS: { label: string; status: JobStatus | undefined }[] = [
  { label: '全部', status: undefined },
  { label: '失败', status: 'FAILED' },
  { label: '运行中', status: 'RUNNING' },
  { label: '排队中', status: 'QUEUED' },
]

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export function BatchDetailPage() {
  const { batchId = '' } = useParams()
  const navigate = useNavigate()
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const batch = useBatch(batchId)
  const summary = useBatchSummary(batchId)
  const cancelBatch = useCancelBatch(batchId)
  const retryFailed = useRetryFailedBatchJobs(batchId)
  const [shardStatus, setShardStatus] = useState<JobStatus | undefined>()

  // **批次还在跑就轮询**——分片在后台生成，状态一直在变
  const batchActive = batch.data?.status === 'RUNNING' || batch.data?.status === 'CREATING'

  const shards = useCursorPage<Schemas['BatchJobResponse']>(`/api/v1/batches/${batchId}/jobs`, {
    limit: 50,
    enabled: Boolean(batchId),
    // **分片在后台生成**——批次在跑的时候列表要跟着走
    pollInterval: batchActive ? 5_000 : 15_000,
  })

  const shardItems = shards.items

  /** 状态筛选在前端做——分片状态要靠后端排序才有意义，前端只做展示过滤。 */
  const visibleShards = useMemo(
    () =>
      shardStatus
        ? shardItems.filter((shard) => shard.job_status === shardStatus)
        : shardItems,
    [shardItems, shardStatus],
  )

  /** 分片耗时来自批次汇总——分片列表接口本身不返回耗时。 */
  const shardSummaryMap = useMemo(() => {
    const map = new Map<number, { duration: number; artifacts: number }>()
    for (const shard of summary.data?.shards ?? []) {
      map.set(shard.parameter_index, {
        duration: shard.duration_seconds,
        artifacts: shard.artifact_count,
      })
    }
    return map
  }, [summary.data])

  /** 状态分布——优先用汇总接口的 by_status，缺失时退回批次自带的分布。 */
  const statusDistribution = useMemo(() => {
    const fromSummary = summary.data?.by_status
    if (fromSummary && Object.keys(fromSummary).length > 0) {
      return fromSummary
    }
    return batch.data?.status_distribution ?? {}
  }, [summary.data, batch.data])

  async function handleExport() {
    try {
      const blob = await exportBatch(batchId)
      const url = URL.createObjectURL(blob)
      window.open(url, '_blank', 'noopener')
      URL.revokeObjectURL(url)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '导出失败')
    }
  }

  async function handleDownloadResults() {
    try {
      const blob = await fetchBatchResults(batchId)
      const url = URL.createObjectURL(blob)
      window.open(url, '_blank', 'noopener')
      URL.revokeObjectURL(url)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '结果打包下载失败')
    }
  }

  const jobColumns: ColumnsType<(typeof shardItems)[number]> = [
    {
      title: '分片序号',
      dataIndex: 'parameter_index',
      key: 'parameter_index',
      width: 100,
      render: (value: number) => <span className="tabular">#{value}</span>,
    },
    {
      title: '作业',
      dataIndex: 'job_id',
      key: 'job_id',
      render: (value: string) => <a onClick={() => navigate(`/jobs/${value}`)}>{value.slice(0, 8)}</a>,
    },
    {
      title: '状态',
      dataIndex: 'job_status',
      key: 'job_status',
      width: 110,
      render: (value: string) => <StatusTag status={value} />,
    },
    {
      title: '耗时',
      key: 'duration',
      width: 110,
      align: 'right',
      render: (_, record) => {
        const duration = shardSummaryMap.get(record.parameter_index)?.duration
        if (duration === undefined) {
          return '—'
        }
        return (
          <span className="tabular">
            {/* **秒数取整**——16.019952 秒没人看得下去 */}
            {duration < 60 ? `${Math.round(duration)} 秒` : `${(duration / 60).toFixed(1)} 分钟`}
          </span>
        )
      },
    },
    {
      title: '产物',
      key: 'artifacts',
      width: 90,
      align: 'right',
      render: (_, record) => {
        const artifacts = shardSummaryMap.get(record.parameter_index)?.artifacts
        return <span className="tabular">{artifacts ?? '—'}</span>
      },
    },
    {
      title: '失败原因',
      dataIndex: 'error_message',
      key: 'error_message',
      render: (value: string | null, record) =>
        value || record.error_code ? (
          <Space direction="vertical" size={2}>
            {value ? (
              <Typography.Text type="danger" style={{ fontSize: 12 }}>
                {value}
              </Typography.Text>
            ) : null}
            {record.error_code ? (
              <Tag color="error" style={{ fontSize: 11 }}>
                {failureCategoryLabel(record.error_code)}
              </Tag>
            ) : null}
          </Space>
        ) : (
          '—'
        ),
    },
  ]

  const data = summary.data
  const finished = data ? data.succeeded + data.failed : 0
  const percent = data && data.total > 0 ? Math.round((finished / data.total) * 100) : 0

  return (
    <Page
      title={
        <Space>
          {batch.data?.name ?? '批次详情'}
          {batch.data ? <StatusTag status={batch.data.status} kind="batch" /> : null}
        </Space>
      }
      description={batch.data ? `共 ${batch.data.total_count} 个分片` : '加载中…'}
      actions={
        <Space wrap>
          <Popconfirm
            title="取消整个批次？"
            description="未派发的分片会被取消，已在跑的作业不受影响。"
            okText="取消批次"
            okButtonProps={{ danger: true }}
            cancelText="再想想"
            onConfirm={() =>
              cancelBatch.mutate(undefined, {
                onSuccess: () => {
                  message.success('已提交取消请求')
                  void queryClient.invalidateQueries({ queryKey: queryKeys.batchSummary(batchId) })
                },
                onError: (error) =>
                  message.error(error instanceof Error ? error.message : '取消失败'),
              })
            }
          >
            <Button icon={<StopOutlined />} loading={cancelBatch.isPending}>
              取消批次
            </Button>
          </Popconfirm>
          <Popconfirm
            title="重试失败的分片？"
            description="只重跑失败的分片，已成功的分片保持不动。"
            okText="重试"
            cancelText="取消"
            onConfirm={() =>
              retryFailed.mutate(undefined, {
                onSuccess: () => {
                  message.success('已发起重试')
                  shards.reset()
                  void queryClient.invalidateQueries({ queryKey: queryKeys.batchSummary(batchId) })
                },
                onError: (error) =>
                  message.error(error instanceof Error ? error.message : '重试失败'),
              })
            }
          >
            <Button icon={<ReloadOutlined />} loading={retryFailed.isPending}>
              重试失败分片
            </Button>
          </Popconfirm>
          <Tooltip title="导出全部失败分片的原因（CSV）">
            <Button icon={<DownloadOutlined />} onClick={() => void handleExport()}>
              导出失败原因
            </Button>
          </Tooltip>
          <Tooltip title="打包下载成功分片的结果文件（ZIP）">
            <Button type="primary" icon={<DownloadOutlined />} onClick={() => void handleDownloadResults()}>
              下载成功结果
            </Button>
          </Tooltip>
        </Space>
      }
    >
      <div className="job-stats">
        <StatCard title="总数" value={data?.total ?? batch.data?.total_count ?? 0} suffix="个" />
        <StatCard
          title="成功"
          value={data?.succeeded ?? 0}
          suffix="个"
          valueStyle={{ color: 'var(--success)' }}
        />
        <StatCard
          title="失败"
          value={data?.failed ?? 0}
          suffix="个"
          valueStyle={{ color: 'var(--danger)' }}
        />
        <StatCard title="未完成" value={data?.unfinished ?? 0} suffix="个" />
        <StatCard
          title="产物"
          value={data ? formatBytes(data.artifact_bytes) : '—'}
          suffix={data ? `${data.artifact_count} 个` : undefined}
          hint={`进度 ${percent}%`}
        />
      </div>

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} lg={10}>
          <Card size="small" className="app-card" title="分片状态分布">
            {Object.keys(statusDistribution).length === 0 ? (
              <EmptyState description="暂无分片状态数据" />
            ) : (
              <PieChart
                option={{
                  tooltip: { trigger: 'item' },
                  legend: { bottom: 0, type: 'scroll' },
                  series: [
                    {
                      type: 'pie',
                      radius: ['42%', '68%'],
                      center: ['50%', '45%'],
                      data: Object.entries(statusDistribution).map(([status, count]) => ({
                        // **饼图上写中文**——枚举值用户得自己翻译
                        name: jobStatusMeta(status).label,
                        value: count,
                      })),
                    },
                  ],
                }}
              />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={14}>
          <Card size="small" className="app-card" title="进度">
            <Progress percent={percent} />
            <Space wrap style={{ marginTop: 12 }}>
              {Object.entries(statusDistribution).map(([status, count]) => (
                <Tag key={status} color="blue">
                  {jobStatusMeta(status).label}：{String(count)}
                </Tag>
              ))}
              {Object.keys(statusDistribution).length === 0 ? (
                <Typography.Text type="secondary">暂无数据</Typography.Text>
              ) : null}
            </Space>
          </Card>
        </Col>
      </Row>

      <Card size="small" className="app-card" title="分片作业">
        <div className="filter-bar" style={{ marginBottom: 8 }}>
          <Space size={6} wrap>
            {/* **快捷筛选**——用户找分片一般就两种："哪些失败了"和"哪些还在跑" */}
            {SHARD_QUICK_FILTERS.map((item) => (
              <Button
                key={item.label}
                size="small"
                type={shardStatus === item.status ? 'primary' : 'default'}
                onClick={() => setShardStatus(item.status)}
              >
                {item.label}
              </Button>
            ))}
            <Select
              allowClear
              placeholder="按状态精确筛选"
              style={{ width: 180 }}
              size="small"
              value={shardStatus}
              onChange={setShardStatus}
              options={JOB_STATUSES.map((item) => ({
                value: item,
                label: jobStatusMeta(item).label,
              }))}
            />
          </Space>
        </div>
        <Table
          size="small"
          rowKey="parameter_index"
          loading={shards.loading}
          columns={jobColumns}
          dataSource={visibleShards}
          pagination={false}
          locale={{ emptyText: <EmptyState description="没有分片作业" /> }}
        />
        <LoadMore
          hasMore={shards.hasMore}
          loading={shards.loadingMore}
          count={visibleShards.length}
          onLoadMore={shards.loadMore}
        />
        {shards.error ? (
          <Typography.Text type="danger" style={{ fontSize: 12 }}>
            加载失败：{shards.error.message}
            <Button type="link" size="small" onClick={shards.reset}>
              重试
            </Button>
          </Typography.Text>
        ) : null}
      </Card>
    </Page>
  )
}
