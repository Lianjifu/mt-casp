/**
 * 批次详情。
 *
 * **五个计数卡 + 进度条**是这一页的主干——用户要看的是"跑到哪了、失败在哪"。
 */

import { DownloadOutlined, StopOutlined, ReloadOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Popconfirm, Progress, Row, Space, Statistic, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useParams, useNavigate } from 'react-router-dom'

import {
  exportBatch,
  fetchBatchResults,
  useBatch,
  useBatchJobs,
  useBatchSummary,
  useCancelBatch,
  useRetryFailedBatchJobs,
} from '@/api/batches'
import { PageHeader } from '@/components/common/PageHeader'
import { StatusTag } from '@/components/common/StatusTag'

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
  const batch = useBatch(batchId)
  const summary = useBatchSummary(batchId)
  const jobs = useBatchJobs(batchId)
  const cancelBatch = useCancelBatch(batchId)
  const retryFailed = useRetryFailedBatchJobs(batchId)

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

  const jobColumns: ColumnsType<NonNullable<typeof jobs.data>['items'][number]> = [
    { title: '分片序号', dataIndex: 'parameter_index', key: 'parameter_index', width: 100 },
    {
      title: '任务',
      dataIndex: 'job_id',
      key: 'job_id',
      render: (value: string) => (
        <a onClick={() => navigate(`/jobs/${value}`)}>{value.slice(0, 8)}</a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'job_status',
      key: 'job_status',
      width: 110,
      render: (value: string) => <StatusTag status={value} />,
    },
    {
      title: '失败原因',
      dataIndex: 'error_message',
      key: 'error_message',
      render: (value: string | null, record) => value ?? record.error_code ?? '—',
    },
  ]

  const data = summary.data
  const finished = data ? data.succeeded + data.failed : 0
  const percent = data && data.total > 0 ? Math.round((finished / data.total) * 100) : 0

  return (
    <>
      <PageHeader
        title={batch.data?.name ?? '批次详情'}
        description={batch.data ? `共 ${batch.data.total_count} 个分片` : '加载中…'}
        extra={
          <Space>
            <Popconfirm
              title="取消整个批次？"
              description="未派发的分片会被取消，已在跑的任务不受影响。"
              okText="取消批次"
              okButtonProps={{ danger: true }}
              cancelText="再想想"
              onConfirm={() =>
                cancelBatch.mutate(undefined, {
                  onSuccess: () => message.success('已提交取消请求'),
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
              okText="重试"
              cancelText="取消"
              onConfirm={() =>
                retryFailed.mutate(undefined, {
                  onSuccess: () => message.success('已发起重试'),
                  onError: (error) =>
                    message.error(error instanceof Error ? error.message : '重试失败'),
                })
              }
            >
              <Button icon={<ReloadOutlined />} loading={retryFailed.isPending}>
                重试失败项
              </Button>
            </Popconfirm>
            <Button icon={<DownloadOutlined />} onClick={() => void handleExport()}>
              导出失败原因
            </Button>
            <Button type="primary" icon={<DownloadOutlined />} onClick={() => void handleDownloadResults()}>
              下载成功结果
            </Button>
          </Space>
        }
      />
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={4}>
          <Card size="small">
            <Statistic title="总数" value={data?.total ?? batch.data?.total_count ?? 0} />
          </Card>
        </Col>
        <Col span={4}>
          <Card size="small">
            <Statistic title="成功" value={data?.succeeded ?? 0} valueStyle={{ color: '#3f8600' }} />
          </Card>
        </Col>
        <Col span={4}>
          <Card size="small">
            <Statistic title="失败" value={data?.failed ?? 0} valueStyle={{ color: '#cf1322' }} />
          </Card>
        </Col>
        <Col span={4}>
          <Card size="small">
            <Statistic title="未完成" value={data?.unfinished ?? 0} />
          </Card>
        </Col>
        <Col span={4}>
          <Card size="small">
            <Statistic
              title="产物"
              value={data ? formatBytes(data.artifact_bytes) : '—'}
              suffix={data ? `${data.artifact_count} 个` : undefined}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card size="small">
            <Typography.Text type="secondary">进度</Typography.Text>
            <Progress percent={percent} />
          </Card>
        </Col>
      </Row>
      <Card size="small" title="分片状态分布" style={{ marginBottom: 16 }}>
        <Space wrap>
          {Object.entries(data?.by_status ?? {}).map(([status, count]) => (
            <Tag key={status} color="blue">
              {status}：{String(count)}
            </Tag>
          ))}
          {(Object.keys(data?.by_status ?? {}).length === 0) ? (
            <Typography.Text type="secondary">暂无数据</Typography.Text>
          ) : null}
        </Space>
      </Card>
      <Card size="small" title="分片任务">
        <Table
          size="small"
          rowKey="parameter_index"
          loading={jobs.isLoading}
          columns={jobColumns}
          dataSource={jobs.data?.items ?? []}
          pagination={{ pageSize: 20 }}
        />
      </Card>
    </>
  )
}
