/**
 * 作业概览。
 *
 * **结果摘要卡是这一页的重点**——用户看的是解析器抽出的指标与判定，
 * 不是文件名的存在与否。所以它排在最前面。
 *
 * **判定与指标分开**——指标是数字，判定是"这次算不算成功"，
 * 两件事混在一张表里会让人找不到自己关心的那个。
 */

import { Card, Descriptions, Empty, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'

import type { JobResponse } from '@/api/common'
import type { Schemas } from '@/api/client'
import { useJobResults } from '@/api/jobs'

/** 计算状态 → 展示口径。NOT_CONVERGED 是业务失败，不是系统错误。 */
const COMPUTATION_STATUS: Record<string, { label: string; color: string }> = {
  CONVERGED: { label: '已收敛', color: 'success' },
  NOT_CONVERGED: { label: '结果未收敛', color: 'warning' },
  INVALID: { label: '结果无效', color: 'error' },
  UNKNOWN: { label: '无法判定', color: 'default' },
}

/** 把任意值转成可展示文本——资源请求与参数的值类型不固定。 */
function asText(value: unknown): string {
  if (value === null || value === undefined || value === '') {
    return '—'
  }
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}

function formatTime(value: string | null | undefined): string {
  if (!value) {
    return '—'
  }
  return new Date(value).toLocaleString('zh-CN')
}

interface MetricValue {
  value?: unknown
  unit?: string
}

/** 一条有效性规则的形状——后端规则引擎给的。 */
interface ValidationRule {
  /** 列表用的行标识——规则本身没有主键 */
  id: string
  metric?: string
  op?: string
  actual?: unknown
  expected?: unknown
  unit?: string
  passed?: boolean
  reason?: string
}

function asRule(value: unknown, index: number): ValidationRule {
  const rule = (typeof value === 'object' && value !== null ? value : {}) as Omit<
    ValidationRule,
    'id'
  >
  return { ...rule, id: `rule-${index}` }
}

/**
 * 有效性判定。
 *
 * **规则单独列出来**——`rules` 里是判定依据，
 * 直接把 JSON 摊在单元格里谁也读不懂；一条规则一行，
 * 指标、实际、期望、判定四件事各占一列。
 */
function ValidationBlock({ validation }: { validation: Record<string, unknown> }) {
  const rules = Array.isArray(validation['rules'])
    ? (validation['rules'] as unknown[]).map(asRule)
    : []
  const converged = validation['converged']
  const status = typeof validation['status'] === 'string' ? validation['status'] : ''
  const reason = typeof validation['reason'] === 'string' ? validation['reason'] : ''
  const missing = Array.isArray(validation['missing_metrics'])
    ? (validation['missing_metrics'] as unknown[]).map(String)
    : []

  const passed = converged === true || status === 'CONVERGED'
  const statusLabel = COMPUTATION_STATUS[status]?.label ?? status
  const conclusion = passed ? '全部规则通过' : '有规则未通过'
  // **理由与结论重复时就不重复说**——"全部规则通过"出现两次没有意义
  const showReason = reason !== '' && reason !== statusLabel && reason !== conclusion

  const ruleColumns: ColumnsType<ValidationRule> = [
    { title: '指标', dataIndex: 'metric', key: 'metric', render: (v?: string) => v ?? '—' },
    {
      title: '实际',
      dataIndex: 'actual',
      key: 'actual',
      align: 'right',
      render: (value: unknown, record) => (
        <span className="tabular">
          {asText(value)}
          {record.unit ? ` ${record.unit}` : ''}
        </span>
      ),
    },
    {
      title: '期望',
      dataIndex: 'expected',
      key: 'expected',
      align: 'right',
      render: (value: unknown, record) => (
        <span className="tabular">
          {asText(value)}
          {record.op ? ` ${record.op}` : ''}
        </span>
      ),
    },
    {
      title: '判定',
      key: 'passed',
      width: 160,
      render: (_, record) => (
        <Space size={6}>
          <Tag color={record.passed ? 'success' : 'error'}>
            {record.passed ? '通过' : '不通过'}
          </Tag>
          {record.reason ? (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {record.reason}
            </Typography.Text>
          ) : null}
        </Space>
      ),
    },
  ]

  return (
    <div className="job-validation">
      <Space size={8} wrap>
        <Tag color={passed ? 'success' : 'error'}>{conclusion}</Tag>
        {status ? <Tag>{statusLabel}</Tag> : null}
        {showReason ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {reason}
          </Typography.Text>
        ) : null}
        {missing.length > 0 ? (
          <Typography.Text type="warning" style={{ fontSize: 12 }}>
            缺少指标：{missing.join('、')}
          </Typography.Text>
        ) : null}
      </Space>
      {rules.length > 0 ? (
        <Table
          size="small"
          rowKey="id"
          pagination={false}
          columns={ruleColumns}
          dataSource={rules}
          style={{ marginTop: 8 }}
        />
      ) : null}
    </div>
  )
}

export function JobOverview({ job }: { job: JobResponse }) {
  const results = useJobResults(job.id)
  const parameters = job.parameters ?? {}
  const resourceRequest = job.resource_request ?? {}
  const inputs = job.input_manifest ?? []

  const metricColumns: ColumnsType<[string, MetricValue]> = [
    {
      title: '指标',
      dataIndex: 0,
      key: 'name',
      render: (name: string) => name,
    },
    {
      title: '值',
      dataIndex: 1,
      key: 'value',
      align: 'right',
      render: (_value: MetricValue, record) => (
        <span className="tabular">
          {record[1]?.value === undefined || record[1]?.value === null
            ? '—'
            : String(record[1].value)}
        </span>
      ),
    },
    {
      title: '单位',
      dataIndex: 1,
      key: 'unit',
      width: 90,
      render: (_value: MetricValue, record) => record[1]?.unit ?? '—',
    },
  ]

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card
        title="结果摘要"
        size="small"
        className="app-card"
        extra={
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            来自解析器与规则引擎，不是文件名
          </Typography.Text>
        }
      >
        {results.isLoading ? (
          <Typography.Text type="secondary">解析中…</Typography.Text>
        ) : !results.data || results.data.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="还没有解析结果——作业未跑完或该软件没有配置解析器"
          />
        ) : (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            {results.data.map((summary: Schemas['JobResultSummaryResponse']) => (
              <div key={summary.id} className="job-summary">
                <div className="job-summary__head">
                  <Tag color={COMPUTATION_STATUS[summary.computation_status]?.color ?? 'default'}>
                    {COMPUTATION_STATUS[summary.computation_status]?.label ??
                      summary.computation_status}
                  </Tag>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    解析器 {summary.parser_key} / {summary.parser_version} · 尝试{' '}
                    {summary.attempt_id.slice(0, 8)}
                  </Typography.Text>
                </div>
                {summary.computation_status === 'NOT_CONVERGED' ? (
                  <Typography.Paragraph type="warning" style={{ marginBottom: 8 }}>
                    数值未收敛——按平台口径这属于业务失败，不会自动重算，
                    需要调整参数后重新提交。
                  </Typography.Paragraph>
                ) : null}
                <Table
                  size="small"
                  rowKey={(row) => row[0]}
                  pagination={false}
                  columns={metricColumns}
                  dataSource={Object.entries(summary.metrics ?? {}) as [string, MetricValue][]}
                  locale={{
                    emptyText: (
                      <Typography.Text type="secondary">这次尝试没有解析出指标</Typography.Text>
                    ),
                  }}
                />
                {summary.validation && Object.keys(summary.validation).length > 0 ? (
                  <div style={{ marginTop: 8 }}>
                    <Typography.Text strong style={{ fontSize: 13 }}>
                      有效性判定
                    </Typography.Text>
                    <ValidationBlock validation={summary.validation} />
                  </div>
                ) : null}
              </div>
            ))}
          </Space>
        )}
      </Card>

      <Card title="参数快照" size="small" className="app-card">
        {Object.keys(parameters).length === 0 ? (
          <Typography.Text type="secondary">该作业没有参数</Typography.Text>
        ) : (
          <Descriptions size="small" column={3} bordered>
            {Object.entries(parameters).map(([key, value]) => (
              <Descriptions.Item key={key} label={key}>
                {asText(value)}
              </Descriptions.Item>
            ))}
          </Descriptions>
        )}
      </Card>

      <Card title="输入文件" size="small" className="app-card">
        {inputs.length === 0 ? (
          <Typography.Text type="secondary">该作业没有输入文件</Typography.Text>
        ) : (
          <Table
            size="small"
            rowKey={(row) => `${row.role}-${row.filename}`}
            pagination={false}
            dataSource={inputs}
            columns={[
              { title: '角色', dataIndex: 'role', key: 'role', width: 140 },
              { title: '文件名', dataIndex: 'filename', key: 'filename' },
              {
                title: '校验和 (sha256)',
                dataIndex: 'checksum_sha256',
                key: 'checksum_sha256',
                render: (value: string) => (
                  <Typography.Text code style={{ fontSize: 11 }}>
                    {value ? `${value.slice(0, 16)}…` : '—'}
                  </Typography.Text>
                ),
              },
            ]}
          />
        )}
      </Card>

      <Card title="资源规格与时间" size="small" className="app-card">
        <Descriptions size="small" column={4} bordered>
          <Descriptions.Item label="CPU 核数">
            {asText(resourceRequest['cpu_cores'])}
          </Descriptions.Item>
          <Descriptions.Item label="内存 (MB)">
            {asText(resourceRequest['mem_mb'])}
          </Descriptions.Item>
          <Descriptions.Item label="GPU 数">
            {asText(resourceRequest['gpu_count'] ?? 0)}
          </Descriptions.Item>
          <Descriptions.Item label="最长运行 (秒)">
            {asText(resourceRequest['max_runtime_seconds'])}
          </Descriptions.Item>
          <Descriptions.Item label="创建时间">{formatTime(job.created_at)}</Descriptions.Item>
          <Descriptions.Item label="排队时间">{formatTime(job.queued_at)}</Descriptions.Item>
          <Descriptions.Item label="开始时间">{formatTime(job.started_at)}</Descriptions.Item>
          <Descriptions.Item label="结束时间">{formatTime(job.finished_at)}</Descriptions.Item>
        </Descriptions>
      </Card>

      {job.error_message ? (
        <Card size="small" title="失败信息" className="app-card">
          <Typography.Text type="danger">{job.error_message}</Typography.Text>
          {job.error_code ? (
            <div>
              <Typography.Text type="secondary">错误码：{job.error_code}</Typography.Text>
            </div>
          ) : null}
        </Card>
      ) : null}
    </Space>
  )
}
