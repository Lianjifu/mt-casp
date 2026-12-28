/**
 * 工作台。
 *
 * **按"该先处理什么"排序**，不是把数据表罗列一遍：
 * 要处理的（失败与卡住的）→ 在跑的（作业与交互式会话）→ 花了的（用量与成本）。
 * 明细在各自页面看，这里只给余量、时长与入口。
 *
 * **时长是这里最该有的信息**——只看状态看不出"这个作业已经排了二十分钟"。
 * 排队时长、运行时长、节点剩余时限都摆出来。
 *
 * **工作台也是启动器**：页头四个入口对应四条主线，
 * 新用户不用先在菜单里找路。
 */

import {
  BookOutlined,
  ClockCircleOutlined,
  DatabaseOutlined,
  DesktopOutlined,
  ExclamationCircleOutlined,
  FileAddOutlined,
  FolderOutlined,
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import { Alert, App, Button, Card, Col, List, Progress, Row, Space, Tag, Tooltip, Typography } from 'antd'
import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'

import { useBatches } from '@/api/batches'
import type { Schemas } from '@/api/client'
import { useJobs, useRetryAnyJob } from '@/api/jobs'
import { useAcceptInvitation, useReceivedInvitations } from '@/api/members'
import { useProjects } from '@/api/projects'
import { useQuotas } from '@/api/quotas'
import { useSessions } from '@/api/sessions'
import { useUsage, useUsageCost } from '@/api/usage'
import { BarChart, baseOption } from '@/components/charts/UsageChart'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { StatusTag } from '@/components/common/StatusTag'
import { useNow } from '@/hooks/useNow'
import { useHasCapability } from '@/store/auth'

/** 还在流程里的状态——它们占着集群的资源。 */
const ACTIVE = ['CREATED', 'VALIDATING', 'QUEUED', 'DISPATCHING', 'SUBMITTED', 'RUNNING', 'COLLECTING']
/** 要人看一眼的状态——要么失败了，要么在等重试。 */
const ATTENTION = ['FAILED', 'RETRY_WAIT', 'REJECTED']
/**
 * 能重试的状态。
 *
 * **只列会出现在"需要处理"里的**——取消是用户自己干的，
 * 不算"要处理"，所以这里不含 CANCELLED。
 */
const RETRYABLE = ['FAILED', 'REJECTED']

export function DashboardPage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const now = useNow()
  const projects = useProjects()
  const jobs = useJobs({ limit: 50 })
  const batches = useBatches({ limit: 5 })
  const sessions = useSessions({ limit: 20 })
  const invitations = useReceivedInvitations()
  const acceptInvite = useAcceptInvitation()

  const canUseUsage = useHasCapability('usage.read')
  // **没有配额读权限就别去问**——接口会 403
  const quotas = useQuotas(canUseUsage)
  const canSeeSessions = useHasCapability('session.read')
  const canSubmit = useHasCapability('job.submit')
  const canRetry = useHasCapability('job.retry')
  const canWriteFile = useHasCapability('file.write')
  const canReadKnowledge = useHasCapability('knowledge.read')

  // 本期用量：**看的是最近 30 天**——一个月内看不到用量，
  // 用户会以为平台没在计费
  const usageWindow = useMemo(() => {
    const to = new Date()
    const from = new Date(to.getTime() - 30 * 24 * 3600 * 1000)
    return { from: from.toISOString(), to: to.toISOString() }
  }, [])
  const usage = useUsage({ ...usageWindow, group_by: 'PROJECT', enabled: canUseUsage })
  const cost = useUsageCost({ enabled: canUseUsage })

  const items = useMemo(() => jobs.data?.items ?? [], [jobs.data])

  const activeJobs = useMemo(() => items.filter((job) => ACTIVE.includes(job.status)), [items])
  const attentionJobs = useMemo(() => items.filter((job) => ATTENTION.includes(job.status)), [items])
  const failedJobs = useMemo(() => items.filter((job) => job.status === 'FAILED'), [items])
  const finishedJobs = useMemo(() => items.filter((job) => job.status === 'SUCCEEDED'), [items])
  const runningSessions = useMemo(
    () => (sessions.data?.items ?? []).filter((item) => item.status === 'RUNNING'),
    [sessions.data],
  )

  /** 成功率——分母是已结束的作业，还在跑的不算。 */
  const successRate = useMemo(() => {
    const done = finishedJobs.length + failedJobs.length
    if (done === 0) {
      return null
    }
    return Math.round((finishedJobs.length / done) * 100)
  }, [finishedJobs, failedJobs])

  /** 排队压力——排队中的作业占活跃作业的比例。 */
  const queuePressure = useMemo(() => {
    if (activeJobs.length === 0) {
      return null
    }
    const queued = activeJobs.filter((job) => job.status === 'QUEUED').length
    return Math.round((queued / activeJobs.length) * 100)
  }, [activeJobs])

  const quota = quotas.data
  const remaining = quota?.remaining_concurrent_jobs

  const usageGroups = useMemo(() => usage.data ?? [], [usage.data])
  const usageTotals = useMemo(
    () =>
      usageGroups.reduce(
        (acc, item) => ({
          coreHours: acc.coreHours + item.core_hours,
          gpuHours: acc.gpuHours + item.gpu_hours,
          storageGbDays: acc.storageGbDays + item.storage_gb_days,
        }),
        { coreHours: 0, gpuHours: 0, storageGbDays: 0 },
      ),
    [usageGroups],
  )

  /** 项目名对照——坐标轴上不能画 UUID。 */
  const projectNames = useMemo(() => {
    const map = new Map<string, string>()
    for (const project of projects.data?.items ?? []) {
      map.set(project.id, project.name)
    }
    return map
  }, [projects.data])

  const usageBars = useMemo(
    () =>
      [...usageGroups]
        .sort((a, b) => b.core_hours - a.core_hours)
        .slice(0, 5)
        .map((item) => ({
          name: projectNames.get(item.dimension_value) ?? item.dimension_value.slice(0, 8),
          value: Number(item.core_hours.toFixed(2)),
        })),
    [usageGroups, projectNames],
  )

  const isEmpty =
    (projects.data?.items.length ?? 0) === 0 &&
    items.length === 0 &&
    runningSessions.length === 0

  return (
    <Page
      title="工作台"
      description={summarize(
        activeJobs.length,
        attentionJobs.length,
        runningSessions.length,
        projects.data?.items.length ?? 0,
      )}
      actions={
        <Space wrap size={8}>
          {canSubmit ? (
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => navigate('/jobs/new')}
            >
              新建作业
            </Button>
          ) : null}
          {canSeeSessions ? (
            <Button icon={<DesktopOutlined />} onClick={() => navigate('/sessions')}>
              交互式会话
            </Button>
          ) : null}
          {canWriteFile ? (
            <Button icon={<FileAddOutlined />} onClick={() => navigate('/files')}>
              文件管理
            </Button>
          ) : null}
          {canReadKnowledge ? (
            <Button icon={<BookOutlined />} onClick={() => navigate('/knowledge')}>
              知识库
            </Button>
          ) : null}
        </Space>
      }
    >
      {(invitations.data ?? []).length > 0 ? (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="有成员邀请等着你接受"
          description={
            <Space direction="vertical" size={4} style={{ width: '100%' }}>
              {(invitations.data ?? []).map((item) => (
                <div key={item.id} className="row-between">
                  <span>
                    {item.scope_name ?? '本租户'} · 租户角色 {item.tenant_role}
                    {item.message ? ` · ${item.message}` : ''}
                  </span>
                  <Button
                    size="small"
                    type="primary"
                    loading={acceptInvite.isPending}
                    onClick={() =>
                      acceptInvite.mutate(item.id, {
                        onSuccess: () => message.success('已接受邀请'),
                        onError: (error) =>
                          message.error(error instanceof Error ? error.message : '接受失败'),
                      })
                    }
                  >
                    接受
                  </Button>
                </div>
              ))}
            </Space>
          }
        />
      ) : null}

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} sm={12} lg={6}>
          <StatCard
            title="待处理"
            value={attentionJobs.length}
            suffix="个"
            hint={attentionJobs.length > 0 ? '失败或等待重试' : '一切正常'}
            valueStyle={attentionJobs.length > 0 ? { color: 'var(--danger)' } : undefined}
            icon={<ExclamationCircleOutlined />}
            onClick={() => navigate('/jobs')}
          />
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <StatCard
            title="运行中的作业"
            value={activeJobs.length}
            suffix="个"
            hint={queuePressure !== null ? `${queuePressure}% 在排队` : '当前空闲'}
            icon={<ThunderboltOutlined />}
            onClick={() => navigate('/jobs')}
          />
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <StatCard
            title="交互式会话"
            value={runningSessions.length}
            suffix="个"
            hint={runningSessions.length > 0 ? '节点仍在时限内' : '没有在跑的节点'}
            icon={<DesktopOutlined />}
            onClick={() => navigate('/sessions')}
          />
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <StatCard
            title="剩余可提交并发"
            value={remaining ?? '—'}
            hint="配额未配置则不限"
            icon={<ClockCircleOutlined />}
            onClick={() => navigate('/usage')}
          />
        </Col>
      </Row>

      {isEmpty ? (
        <Card size="small" className="app-card" title="从这里开始">
          <GettingStarted onNavigate={navigate} canSubmit={canSubmit} />
        </Card>
      ) : null}

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={15}>
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            {attentionJobs.length > 0 ? (
              <AttentionCard
                jobs={attentionJobs}
                canRetry={canRetry}
                onOpen={(id) => navigate(`/jobs/${id}`)}
                onAll={() => navigate('/jobs')}
                onRetried={() => {
                  message.success('已发起重试')
                  void jobs.refetch()
                }}
              />
            ) : null}

            <Card
              size="small"
              className="app-card"
              title="进行中的作业"
              extra={
                <Space size={12}>
                  {successRate !== null ? (
                    // **成功率挂在最近 50 个作业上**——口径写在明面上，
                    // 别让人以为这是全量统计
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      近期成功率 {successRate}%
                    </Typography.Text>
                  ) : null}
                  <a onClick={() => navigate('/jobs')}>全部</a>
                </Space>
              }
            >
              {activeJobs.length === 0 ? (
                <EmptyState description="当前没有进行中的作业" compact />
              ) : (
                <List
                  size="small"
                  dataSource={activeJobs.slice(0, 8)}
                  renderItem={(job) => (
                    <List.Item
                      className="clickable-row"
                      onClick={() => navigate(`/jobs/${job.id}`)}
                    >
                      <Space>
                        <StatusTag status={job.status} />
                        <span>{job.name ?? job.id.slice(0, 8)}</span>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {elapsedOf(job, now)}
                        </Typography.Text>
                      </Space>
                      <Tag>优先级 {job.priority}</Tag>
                    </List.Item>
                  )}
                />
              )}
            </Card>

            <Card
              size="small"
              className="app-card"
              title="最近批次"
              extra={<a onClick={() => navigate('/batches')}>全部</a>}
            >
              {(batches.data?.items ?? []).length === 0 ? (
                <EmptyState description="还没有批次" compact />
              ) : (
                <List
                  size="small"
                  dataSource={batches.data?.items ?? []}
                  renderItem={(batch) => (
                    <List.Item
                      className="clickable-row"
                      onClick={() => navigate(`/batches/${batch.id}`)}
                    >
                      <Space>
                        <StatusTag status={batch.status} kind="batch" />
                        <span>{batch.name}</span>
                      </Space>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {batch.success_count}/{batch.total_count}
                      </Typography.Text>
                    </List.Item>
                  )}
                />
              )}
            </Card>
          </Space>
        </Col>

        <Col xs={24} lg={9}>
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            {canSeeSessions ? (
              <Card
                size="small"
                className="app-card"
                title="交互式会话"
                extra={<a onClick={() => navigate('/sessions')}>全部</a>}
              >
                {runningSessions.length === 0 ? (
                  <EmptyState description="没有运行中的会话节点" compact />
                ) : (
                  <List
                    size="small"
                    dataSource={runningSessions.slice(0, 5)}
                    renderItem={(session) => (
                      <List.Item
                        className="clickable-row"
                        onClick={() => navigate(`/sessions/${session.id}`)}
                      >
                        <Space direction="vertical" size={2}>
                          <span>{session.name}</span>
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {session.cpu_cores} 核 · {Math.round(session.mem_mb / 1024)} GB
                          </Typography.Text>
                        </Space>
                        <Tooltip title="节点到点会被自动回收">
                          <Tag color="processing">{remainingOf(session.expires_at, now)}</Tag>
                        </Tooltip>
                      </List.Item>
                    )}
                  />
                )}
              </Card>
            ) : null}

            <Card size="small" className="app-card" title="配额余量">
              <QuotaRow
                icon={<ThunderboltOutlined />}
                label="并发作业"
                used={quota?.active_jobs ?? 0}
                limit={quota?.max_concurrent_jobs ?? 0}
              />
              <QuotaRow
                icon={<DatabaseOutlined />}
                label="内存"
                used={quota?.used_mem_mb ?? 0}
                limit={quota?.max_mem_mb ?? 0}
                unit="MB"
              />
              <QuotaRow
                icon={<FolderOutlined />}
                label="CPU 核数"
                used={quota?.used_cpu_cores ?? 0}
                limit={quota?.max_cpu_cores ?? 0}
                unit="核"
              />
              <QuotaRow
                icon={<ThunderboltOutlined />}
                label="GPU"
                used={quota?.used_gpu_count ?? 0}
                limit={quota?.max_gpu_count ?? 0}
                unit="卡"
              />
              <QuotaRow
                icon={<ClockCircleOutlined />}
                label="周期核时"
                used={quota?.used_core_hours_period ?? 0}
                limit={quota?.max_core_hours_period ?? 0}
                unit="h"
              />
            </Card>

          </Space>
        </Col>
      </Row>

      {canUseUsage ? (
        <Card
          size="small"
          className="app-card"
          style={{ marginTop: 16 }}
          title="用量与成本"
          extra={<a onClick={() => navigate('/usage')}>全部用量</a>}
        >
          <Row gutter={[16, 16]}>
            <Col xs={24} lg={7}>
              <Space direction="vertical" size={12} style={{ width: '100%' }}>
                <UsageFigure label="核时 · 近 30 天" value={usageTotals.coreHours.toFixed(1)} unit="h" />
                <UsageFigure label="GPU 时 · 近 30 天" value={usageTotals.gpuHours.toFixed(1)} unit="h" />
                <UsageFigure
                  label="存储 · 近 30 天"
                  value={usageTotals.storageGbDays.toFixed(1)}
                  unit="GB·天"
                />
                {cost.data ? (
                  // **成本是累计口径**——后端按全部已记录用量与生效单价估算，
                  // 不是近 30 天，标签要说清楚，别让人把两个数放一起比
                  <UsageFigure
                    label="成本估算 · 累计"
                    value={cost.data.total.toFixed(2)}
                    unit={cost.data.currency}
                  />
                ) : null}
              </Space>
            </Col>
            <Col xs={24} lg={17}>
              {usageBars.length === 0 ? (
                <EmptyState description="近 30 天还没有用量记录" compact />
              ) : (
                <BarChart
                  height={220}
                  option={{
                    ...baseOption,
                    grid: { left: 90, right: 32, top: 16, bottom: 24 },
                    xAxis: { type: 'value', name: '核时' },
                    title: {
                      text: '各项目核时 Top 5（近 30 天）',
                      left: 0,
                      textStyle: { fontSize: 12, fontWeight: 'normal' },
                    },
                    yAxis: { type: 'category', data: usageBars.map((item) => item.name).reverse() },
                    series: [
                      {
                        type: 'bar',
                        data: usageBars.map((item) => item.value).reverse(),
                        itemStyle: { color: '#2563eb' },
                        barMaxWidth: 18,
                      },
                    ],
                  }}
                />
              )}
            </Col>
          </Row>
        </Card>
      ) : null}
    </Page>
  )
}

/** 一句话概括——**先说该处理的**，再说手上有多少东西。 */
function summarize(
  active: number,
  attention: number,
  sessions: number,
  projects: number,
): string {
  const parts: string[] = []
  if (attention > 0) {
    parts.push(`${attention} 个作业要处理`)
  }
  if (active > 0) {
    parts.push(`${active} 个作业在跑`)
  }
  if (sessions > 0) {
    parts.push(`${sessions} 个交互式会话在运行`)
  }
  if (parts.length === 0) {
    return projects > 0
      ? `你有 ${projects} 个项目，当前没有在跑的作业，也没有要处理的事。`
      : '平台空闲——没有在跑的作业，也没有要处理的事。'
  }
  return `你有 ${projects} 个项目，${parts.join('、')}。`
}

/**
 * 要处理的作业。
 *
 * **失败原因直接摆出来**——只给一个"失败"标签，用户还得点进去才知道为什么。
 */
function AttentionCard({
  jobs,
  canRetry,
  onOpen,
  onAll,
  onRetried,
}: {
  jobs: Schemas['JobResponse'][]
  canRetry: boolean
  onOpen: (id: string) => void
  onAll: () => void
  onRetried: () => void
}) {
  const { message } = App.useApp()
  const retry = useRetryAnyJob()

  return (
    <Card
      size="small"
      className="app-card"
      title={
        <Space size={8}>
          <span>需要处理</span>
          <Tag color="error">{jobs.length}</Tag>
        </Space>
      }
      extra={<a onClick={onAll}>全部</a>}
    >
      <List
        size="small"
        dataSource={jobs.slice(0, 5)}
        renderItem={(job) => (
          <List.Item className="clickable-row" onClick={() => onOpen(job.id)}>
            <Space direction="vertical" size={2} style={{ minWidth: 0, flex: 1 }}>
              <Space size={8}>
                <StatusTag status={job.status} />
                <span>{job.name ?? job.id.slice(0, 8)}</span>
              </Space>
              {job.error_message ? (
                <Typography.Text
                  type="secondary"
                  style={{ fontSize: 12 }}
                  ellipsis={{ tooltip: job.error_message }}
                >
                  {job.error_message}
                </Typography.Text>
              ) : null}
            </Space>
            {canRetry && RETRYABLE.includes(job.status) ? (
              <Button
                size="small"
                icon={<ReloadOutlined />}
                loading={retry.isPending}
                onClick={(event) => {
                  event.stopPropagation()
                  retry.mutate(job.id, {
                    onSuccess: onRetried,
                    onError: (error) =>
                      message.error(error instanceof Error ? error.message : '重试失败'),
                  })
                }}
              >
                重试
              </Button>
            ) : null}
          </List.Item>
        )}
      />
    </Card>
  )
}

/** 新用户引导——**别让空页面变成死路**。 */
function GettingStarted({
  onNavigate,
  canSubmit,
}: {
  onNavigate: (path: string) => void
  canSubmit: boolean
}) {
  const steps = [
    { title: '建个项目', desc: '项目是数据边界——文件、作业、成员都挂在它下面。', action: '项目管理', path: '/projects' },
    { title: '传份输入', desc: '输入文件先落到文件管理，作业提交时按产物引用。', action: '文件管理', path: '/files' },
    {
      title: '提第一个作业',
      desc: '选模板、填参数与资源规格，提交后由调度器派发到集群。',
      action: '新建作业',
      path: '/jobs/new',
    },
  ]
  return (
    <List
      dataSource={steps}
      renderItem={(step, index) => (
        <List.Item>
          <Space align="start" size={12} style={{ width: '100%' }}>
            <Tag color="processing">{index + 1}</Tag>
            <Space direction="vertical" size={2} style={{ flex: 1, minWidth: 0 }}>
              <span>{step.title}</span>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {step.desc}
              </Typography.Text>
            </Space>
            <Button
              size="small"
              disabled={step.path === '/jobs/new' && !canSubmit}
              onClick={() => onNavigate(step.path)}
            >
              {step.action}
            </Button>
          </Space>
        </List.Item>
      )}
    />
  )
}

/** 用量数字。 */
function UsageFigure({ label, value, unit }: { label: string; value: string; unit: string }) {
  return (
    <div>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {label}
      </Typography.Text>
      <div style={{ fontSize: 22, fontWeight: 600 }}>
        {value}
        <span style={{ fontSize: 12, marginLeft: 4, color: 'var(--text-secondary)' }}>{unit}</span>
      </div>
    </div>
  )
}

/** 配额余量一行。**上限为 0 表示不限**——这时不画进度条。 */
function QuotaRow({
  icon,
  label,
  used,
  limit,
  unit = '',
}: {
  icon: React.ReactNode
  label: string
  used: number
  limit: number
  unit?: string
}) {
  const unlimited = limit <= 0
  const percent = unlimited ? 0 : Math.min(100, Math.round((used / limit) * 100))
  return (
    <div style={{ marginBottom: 12 }}>
      <Space style={{ width: '100%', justifyContent: 'space-between' }} size={8}>
        <Typography.Text style={{ fontSize: 13 }}>
          <Space size={6}>
            {icon}
            {label}
          </Space>
        </Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {used}
          {unit}
          {unlimited ? ' / 不限' : ` / ${limit}${unit}`}
        </Typography.Text>
      </Space>
      {unlimited ? (
        <div style={{ height: 4, borderRadius: 999, background: 'var(--surface-active)', marginTop: 6 }} />
      ) : (
        <Progress
          percent={percent}
          showInfo={false}
          size="small"
          strokeColor={percent >= 90 ? 'var(--danger)' : 'var(--brand-500)'}
          style={{ marginTop: 2 }}
        />
      )}
    </div>
  )
}

/** 作业已经耗了多久——排队算等待，运行算执行。 */
function elapsedOf(job: Schemas['JobResponse'], now: number): string {
  if (job.status === 'QUEUED' && job.queued_at) {
    return `已等待 ${formatDuration((now - new Date(job.queued_at).getTime()) / 1000)}`
  }
  if (job.started_at && ACTIVE.includes(job.status)) {
    return `已运行 ${formatDuration((now - new Date(job.started_at).getTime()) / 1000)}`
  }
  if (job.created_at) {
    return `已提交 ${formatDuration((now - new Date(job.created_at).getTime()) / 1000)}`
  }
  return ''
}

/** 会话节点还剩多久。 */
function remainingOf(expiresAt: string | null | undefined, now: number): string {
  if (!expiresAt) {
    return '不限时'
  }
  const seconds = Math.max(0, Math.round((new Date(expiresAt).getTime() - now) / 1000))
  return `剩 ${formatDuration(seconds)}`
}

/** 秒数说人话——超过一分钟就不说秒了。 */
function formatDuration(seconds: number): string {
  if (seconds < 60) {
    return `${Math.max(0, Math.round(seconds))} 秒`
  }
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) {
    return `${minutes} 分`
  }
  const hours = Math.floor(minutes / 60)
  return `${hours} 小时 ${minutes % 60} 分`
}
