/**
 * 用量统计。
 *
 * **用量与成本在同一时间窗下展示**——两个页面数字对不上是常见投诉，
 * 这里把口径固定在同一处。
 *
 * **只有按月份分组才画趋势**——按项目或按作业分组时横轴不是时间，
 * 硬画成折线会被读成时间序列，所以那两种分组只给横向分布图。
 */

import { DownloadOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  DatePicker,
  Row,
  Segmented,
  Select,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import dayjs, { type Dayjs } from 'dayjs'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { UsageRecordResponse } from '@/api/common'
import { useJobs } from '@/api/jobs'
import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { exportUsage, useUsage, useUsageCost } from '@/api/usage'
import { BarChart, LineChart, PieChart, baseOption } from '@/components/charts/UsageChart'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { resourceTypeLabel } from '@/constants/resources'

type RangeKey = 'today' | 'week' | 'month' | 'custom'

function rangeOf(key: RangeKey, custom?: [Dayjs | null, Dayjs | null]): { from?: string; to?: string } {
  const now = dayjs()
  switch (key) {
    case 'today':
      return { from: now.startOf('day').toISOString(), to: now.endOf('day').toISOString() }
    case 'week':
      return { from: now.subtract(7, 'day').toISOString(), to: now.toISOString() }
    case 'month':
      return { from: now.subtract(30, 'day').toISOString(), to: now.toISOString() }
    case 'custom':
      return {
        from: custom?.[0]?.toISOString(),
        to: custom?.[1]?.toISOString(),
      }
    default:
      return {}
  }
}

export function UsagePage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const [rangeKey, setRangeKey] = useState<RangeKey>('month')
  const [custom, setCustom] = useState<[Dayjs | null, Dayjs | null] | undefined>()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [groupBy, setGroupBy] = useState<'PROJECT' | 'JOB' | 'MONTH' | 'USER' | 'SOFTWARE'>(
    'PROJECT',
  )

  const projects = useProjects()
  // 按作业分组时需要作业名来画图——只在真的选了这个维度时才拉，
  // 不然每次进页面都白拉一整份作业列表
  const jobs = useJobs({ limit: 200, enabled: groupBy === 'JOB' })
  const jobNames = useMemo(() => {
    const map = new Map<string, string>()
    for (const job of jobs.data?.items ?? []) {
      map.set(job.id, job.name ?? job.id.slice(0, 8))
    }
    return map
  }, [jobs.data])
  // 时间窗必须稳定——每次渲染都重新算 dayjs() 会得到新的时间戳，
  // query key 随之变化，用量接口会被无限重取。
  const timeWindow = useMemo(() => rangeOf(rangeKey, custom), [rangeKey, custom])
  const usage = useUsage({
    project_id: projectId,
    from: timeWindow.from,
    to: timeWindow.to,
    group_by: groupBy,
  })
  const cost = useUsageCost({ project_id: projectId })

  // 流水用游标分页——后端给的是不透明游标，客户端翻页翻不到第 51 条
  const recordQuery = useMemo(
    () => ({ project_id: projectId, from: timeWindow.from, to: timeWindow.to }),
    [projectId, timeWindow],
  )
  const records = useCursorPage<UsageRecordResponse>('/api/v1/usage/records', {
    query: recordQuery,
    limit: 50,
  })

  const groups = useMemo(() => usage.data ?? [], [usage.data])

  const totals = useMemo(
    () =>
      groups.reduce(
        (acc, item) => ({
          coreHours: acc.coreHours + item.core_hours,
          gpuHours: acc.gpuHours + item.gpu_hours,
          memGbHours: acc.memGbHours + item.mem_gb_hours,
          storageGbDays: acc.storageGbDays + item.storage_gb_days,
          records: acc.records + item.records,
        }),
        { coreHours: 0, gpuHours: 0, memGbHours: 0, storageGbDays: 0, records: 0 },
      ),
    [groups],
  )

  /**
   * 分组维度值 → 人类可读的标签。
   *
   * **后端给的是维度 ID**（项目 UUID、作业 UUID、月份字符串），
   * 直接画到坐标轴上就是一串 UUID。这里换成项目名 / 作业名，
   * 换不到就退回短 ID——不能凭空编名字。
   */
  const dimensionLabel = useMemo(() => {
    const projectNames = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      projectNames.set(project.id, project.name)
    }
    return (value: string): string => {
      if (groupBy === 'MONTH') {
        return value
      }
      if (groupBy === 'PROJECT') {
        return projectNames.get(value) ?? value.slice(0, 8)
      }
      if (groupBy === 'USER' || groupBy === 'SOFTWARE') {
        // 后端已经换成了邮箱与软件名——这里别再改
        return value
      }
      return jobNames.get(value) ?? value.slice(0, 8)
    }
  }, [projects.data, groupBy, jobNames])

  /** 横向分布图的数据——按核时从多到少取前 10 个分组。 */
  const top10 = useMemo(
    () =>
      [...groups]
        .sort((a, b) => b.core_hours - a.core_hours)
        .slice(0, 10)
        .map((item) => ({ name: dimensionLabel(item.dimension_value), value: item.core_hours })),
    [groups, dimensionLabel],
  )

  /** 按月份分组时排序才有意义——月份字符串字典序即时间序。 */
  const monthly = useMemo(
    () =>
      groupBy === 'MONTH'
        ? [...groups].sort((a, b) => a.dimension_value.localeCompare(b.dimension_value))
        : [],
    [groups, groupBy],
  )

  const costLines = useMemo(() => cost.data?.lines ?? [], [cost.data])

  /**
   * 成本构成——**按资源类型合并**。
   *
   * 后端逐条用量给成本明细，一百条用量就是一百行；直接喂饼图会画出一百个
   * 同名扇区，图例糊成一片。合并后才是"成本花在哪几类资源上"。
   *
   * 表格也用这份合并结果——**同一价簿里一种资源类型只有一个单价**，
   * 合并后的数量与金额跟逐条相加完全相等。
   */
  const costByResource = useMemo(() => {
    const totals = new Map<string, { quantity: number; amount: number; line: (typeof costLines)[number] }>()
    for (const line of costLines) {
      const current = totals.get(line.resource_type)
      if (current) {
        current.quantity += line.quantity
        current.amount += line.amount
        continue
      }
      totals.set(line.resource_type, { quantity: line.quantity, amount: line.amount, line })
    }
    return [...totals.entries()]
      .map(([resourceType, total]) => ({
        resource_type: resourceType,
        label: resourceTypeLabel(resourceType),
        quantity: total.quantity,
        unit: total.line.unit,
        unit_price: total.line.unit_price,
        amount: total.amount,
      }))
      .sort((a, b) => b.amount - a.amount)
  }, [costLines])

  async function handleExport() {
    try {
      const blob = await exportUsage({
        project_id: projectId,
        from: timeWindow.from,
        to: timeWindow.to,
      })
      const url = URL.createObjectURL(blob)
      window.open(url, '_blank', 'noopener')
      URL.revokeObjectURL(url)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '导出失败')
    }
  }

  const recordColumns: ColumnsType<UsageRecordResponse> = [
    {
      title: '作业',
      dataIndex: 'job_id',
      key: 'job_id',
      render: (value: string) => <a onClick={() => navigate(`/jobs/${value}`)}>{value.slice(0, 8)}</a>,
    },
    { title: '来源', dataIndex: 'source', key: 'source', width: 130 },
    {
      title: '核时',
      dataIndex: 'core_hours',
      key: 'core_hours',
      width: 110,
      align: 'right',
      render: (value: number) => <span className="tabular">{value.toFixed(2)}</span>,
    },
    {
      title: '卡时',
      dataIndex: 'gpu_hours',
      key: 'gpu_hours',
      width: 110,
      align: 'right',
      render: (value: number) => <span className="tabular">{value.toFixed(2)}</span>,
    },
    {
      title: '内存 GB·h',
      dataIndex: 'mem_gb_hours',
      key: 'mem_gb_hours',
      width: 120,
      align: 'right',
      render: (value: number) => <span className="tabular">{value.toFixed(2)}</span>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (value: string) => (
        <Tag color={value === 'VOID' ? 'default' : 'blue'}>{value}</Tag>
      ),
    },
    {
      title: '记录时间',
      dataIndex: 'recorded_at',
      key: 'recorded_at',
      width: 180,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
  ]

  const costColumns: ColumnsType<(typeof costByResource)[number]> = [
    {
      title: '资源类型',
      dataIndex: 'label',
      key: 'resource_type',
      render: (value: string) => value,
    },
    {
      title: '数量',
      dataIndex: 'quantity',
      key: 'quantity',
      width: 140,
      align: 'right',
      render: (value: number, record) => (
        <span className="tabular">
          {value.toLocaleString('zh-CN')} {record.unit}
        </span>
      ),
    },
    {
      title: '单价',
      dataIndex: 'unit_price',
      key: 'unit_price',
      width: 130,
      align: 'right',
      render: (value: number) => (
        <span className="tabular">
          {value.toFixed(4)} {cost.data?.currency ?? 'CNY'}
        </span>
      ),
    },
    {
      title: '金额',
      dataIndex: 'amount',
      key: 'amount',
      width: 140,
      align: 'right',
      render: (value: number) => (
        <span className="tabular">
          {value.toFixed(2)} {cost.data?.currency ?? 'CNY'}
        </span>
      ),
    },
  ]

  return (
    <Page
      title="用量统计"
      description="核时、卡时、内存与存储的口径都来自调度器记账；成本按生效单价换算。"
      actions={
        <Button icon={<DownloadOutlined />} onClick={() => void handleExport()}>
          导出明细
        </Button>
      }
      filters={
        <>
          <Segmented
            value={rangeKey}
            onChange={(value) => setRangeKey(value as RangeKey)}
            options={[
              { label: '今日', value: 'today' },
              { label: '近 7 天', value: 'week' },
              { label: '近 30 天', value: 'month' },
              { label: '自定义', value: 'custom' },
            ]}
          />
          {rangeKey === 'custom' ? (
            <DatePicker.RangePicker
              onChange={(value) => setCustom(value as [Dayjs | null, Dayjs | null] | undefined)}
            />
          ) : null}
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
          <Select
            value={groupBy}
            style={{ width: 140 }}
            onChange={setGroupBy}
            options={[
              { value: 'PROJECT', label: '按项目' },
              { value: 'JOB', label: '按作业' },
              { value: 'MONTH', label: '按月份' },
              { value: 'USER', label: '按人' },
              { value: 'SOFTWARE', label: '按软件' },
            ]}
          />
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={4}>
          <StatCard title="总核时" value={totals.coreHours} precision={2} suffix="h" />
        </Col>
        <Col xs={12} lg={4}>
          <StatCard title="总卡时" value={totals.gpuHours} precision={2} suffix="h" />
        </Col>
        <Col xs={12} lg={4}>
          <StatCard title="总内存" value={totals.memGbHours} precision={2} suffix="GB·h" />
        </Col>
        <Col xs={12} lg={4}>
          <StatCard title="存储" value={totals.storageGbDays} precision={2} suffix="GB·天" />
        </Col>
        <Col xs={12} lg={4}>
          <StatCard
            title="成本"
            value={cost.data?.total ?? 0}
            precision={2}
            suffix={cost.data?.currency ?? 'CNY'}
          />
        </Col>
        <Col xs={12} lg={4}>
          <StatCard title="计量条数" value={totals.records} suffix="条" />
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} lg={12}>
          <Card
            size="small"
            className="app-card"
            title={groupBy === 'MONTH' ? '月度用量（核时）' : '用量分布（核时 Top 10）'}
          >
            {top10.length === 0 || top10.every((item) => item.value === 0) ? (
              <EmptyState description="这个时间窗内没有可分组的用量" />
            ) : (
              <BarChart
                option={{
                  ...baseOption,
                  grid: { left: 8, right: 32, top: 16, bottom: 24, containLabel: true },
                  tooltip: { trigger: 'axis' },
                  xAxis: { type: 'value' },
                  yAxis: { type: 'category', data: top10.map((item) => item.name).reverse() },
                  series: [
                    {
                      type: 'bar',
                      data: top10.map((item) => item.value).reverse(),
                      itemStyle: { color: '#2563eb' },
                    },
                  ],
                }}
              />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" className="app-card" title="成本构成">
            {costLines.length === 0 ? (
              <EmptyState description="当前没有可拆分的成本明细" />
            ) : (
              <PieChart
                option={{
                  ...baseOption,
                  tooltip: { trigger: 'item' },
                  legend: { bottom: 0, type: 'scroll' },
                  series: [
                    {
                      type: 'pie',
                      radius: ['42%', '68%'],
                      center: ['50%', '45%'],
                      data: costByResource.map((item) => ({ name: item.label, value: item.amount })),
                    },
                  ],
                }}
              />
            )}
          </Card>
        </Col>
      </Row>

      {groupBy === 'MONTH' ? (
        <Card size="small" className="app-card" title="月度趋势" style={{ marginBottom: 16 }}>
          <LineChart
            option={{
              ...baseOption,
              xAxis: { type: 'category', data: monthly.map((item) => item.dimension_value) },
              yAxis: { type: 'value' },
              series: [
                { name: '核时', type: 'line', smooth: true, data: monthly.map((item) => item.core_hours) },
                { name: '卡时', type: 'line', smooth: true, data: monthly.map((item) => item.gpu_hours) },
              ],
            }}
          />
        </Card>
      ) : (
        <Card size="small" className="app-card" title="趋势" style={{ marginBottom: 16 }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            按项目或按作业分组时横轴不是时间，画成折线会被误读成时间序列——切到「按月份」查看趋势。
          </Typography.Text>
        </Card>
      )}

      <Card size="small" className="app-card" title="成本明细" style={{ marginBottom: 16 }}>
        <Typography.Text
          type="secondary"
          style={{ fontSize: 12, marginBottom: 12, display: 'block' }}
        >
          价目表：{cost.data?.price_book_name || '—'}
          {cost.data?.effective_from ? ` · 生效自 ${cost.data.effective_from}` : ''}
        </Typography.Text>
        <Table
          size="small"
          rowKey="resource_type"
          columns={costColumns}
          dataSource={costByResource}
          pagination={false}
          locale={{ emptyText: <EmptyState description="暂无成本明细" /> }}
        />
      </Card>

      <Card size="small" className="app-card" title="用量明细">
        <Table
          size="small"
          rowKey="id"
          loading={records.loading}
          columns={recordColumns}
          dataSource={records.items}
          pagination={false}
          locale={{ emptyText: <EmptyState description="该时间窗内没有计量流水" /> }}
        />
        <LoadMore
          hasMore={records.hasMore}
          loading={records.loadingMore}
          count={records.items.length}
          onLoadMore={records.loadMore}
        />
        {records.error ? (
          <Typography.Text type="danger" style={{ fontSize: 12 }}>
            加载失败：{records.error.message}
            <Button type="link" size="small" onClick={records.reset}>
              重试
            </Button>
          </Typography.Text>
        ) : null}
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          存储用量按月快照统计，口径是「当期峰值」，不在流水表里。
        </Typography.Text>
      </Card>
    </Page>
  )
}
