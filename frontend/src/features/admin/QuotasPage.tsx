/**
 * 配额管理。
 *
 * **一眼看到所有租户的配额**——而不是先选租户、再看一个空表单。
 * 逐租户拉配额是 N 次请求，但租户数量很小，这个代价换来的可读性值。
 *
 * **未配置不是错误**——后端对没配过配额的租户返回 404，
 * 那是「未配置」，页面上显示成"未配置"而不是报错。
 *
 * **编辑放抽屉里**——表格是"看"的，抽屉是"改"的，两者不打架。
 */

import { EditOutlined, ReloadOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { App, Button, Card, Col, DatePicker, Drawer, Form, InputNumber, Row, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import dayjs, { type Dayjs } from 'dayjs'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { fetchAdminQuota, useTenants, useUpdateAdminQuota } from '@/api/admin'
import { ApiError, api, type Schemas } from '@/api/client'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface QuotaForm {
  max_concurrent_jobs: number
  max_cpu_cores: number
  max_gpu_count: number
  max_mem_mb: number
  max_storage_mb: number
  max_core_hours_period: number
  period?: [Dayjs, Dayjs] | null
}

/** 一个租户的配额快照：上限 + 当前占用。 */
interface TenantQuotaView {
  /** 后端没有配额行——"未配置" */
  configured: boolean
  /** 生效上限；未配置时为空 */
  quota: Schemas['QuotaAdminResponse'] | null
  /** 已用值；拿不到时为空 */
  usage: Schemas['QuotaResponse'] | null
}

/**
 * 逐租户拉配额。
 *
 * **两个接口拼起来**——`/admin/quotas/{id}` 给上限，
 * `/quotas`（带上目标租户头）给当前占用。
 * 缺一个都拼不出"是否触顶"。
 */
async function fetchQuotaViews(
  tenants: Schemas['TenantResponse'][],
): Promise<Record<string, TenantQuotaView>> {
  const entries = await Promise.all(
    tenants.map(async (tenant): Promise<[string, TenantQuotaView]> => {
      let quota: Schemas['QuotaAdminResponse'] | null = null
      try {
        quota = await fetchAdminQuota(tenant.id)
      } catch (error) {
        // 没配过配额的租户后端返回 404——那是「未配置」，不是错误
        if (!(error instanceof ApiError) || error.status !== 404) {
          throw error
        }
      }

      let usage: Schemas['QuotaResponse'] | null = null
      try {
        usage = await api.get<Schemas['QuotaResponse']>('/api/v1/quotas', {
          tenant: false,
          headers: { 'X-Tenant-Id': tenant.id },
        })
      } catch {
        // 占用信息拿不到就只是少了"触顶"判断，不该让整页失败
        usage = null
      }

      return [tenant.id, { configured: quota !== null, quota, usage }]
    }),
  )
  return Object.fromEntries(entries)
}

/** 某个维度是否已经打满——上限为 0 表示不限，不算触顶。 */
function isAtLimit(used: number, limit: number): boolean {
  return limit > 0 && used >= limit
}

export function QuotasPage() {
  const { message } = App.useApp()
  const [form] = Form.useForm<QuotaForm>()
  const [editing, setEditing] = useState<string | undefined>()
  const [params, setParams] = useSearchParams()
  const tenants = useTenants()
  const tenantList = useMemo(() => tenants.data ?? [], [tenants.data])

  const overview = useQuery({
    queryKey: ['admin-quota-overview', tenantList.map((tenant) => tenant.id).join(',')],
    queryFn: () => fetchQuotaViews(tenantList),
    enabled: tenantList.length > 0,
    staleTime: 30_000,
  })

  const views = useMemo(() => overview.data ?? {}, [overview.data])

  const stats = useMemo(() => {
    const configured = Object.values(views).filter((view) => view.configured).length
    const unlimited = tenantList.length - configured
    const atLimit = Object.values(views).filter((view) => isAtLimitTenant(view)).length
    return { configured, unlimited, atLimit }
  }, [views, tenantList.length])

  // 从租户详情页跳过来时带上 ?tenant=，直接打开对应租户的编辑抽屉
  const linkedTenant = params.get('tenant')
  useEffect(() => {
    if (linkedTenant && !editing && tenantList.length > 0) {
      setEditing(linkedTenant)
    }
  }, [linkedTenant, editing, tenantList.length])

  const editingTenant = tenantList.find((tenant) => tenant.id === editing)
  const editingView = editing ? views[editing] : undefined
  const update = useUpdateAdminQuota(editing ?? '')
  // 周期窗口有没有被用户动过——没动过就原样带回，免得整行覆盖时把窗口抹了
  const [periodTouched, setPeriodTouched] = useState(false)
  const [originalPeriod, setOriginalPeriod] = useState<{
    start: string | null
    end: string | null
  }>({ start: null, end: null })

  // 打开抽屉时把当前配额填进表单
  useEffect(() => {
    if (!editing) {
      return
    }
    const quota = editingView?.quota
    // 先清掉上一次的表单值，避免换租户时残留旧数字
    form.resetFields()
    setPeriodTouched(false)
    setOriginalPeriod({ start: quota?.period_start ?? null, end: quota?.period_end ?? null })
    form.setFieldsValue({
      max_concurrent_jobs: quota?.max_concurrent_jobs ?? 0,
      max_cpu_cores: quota?.max_cpu_cores ?? 0,
      max_gpu_count: quota?.max_gpu_count ?? 0,
      max_mem_mb: quota?.max_mem_mb ?? 0,
      max_storage_mb: quota?.max_storage_mb ?? 0,
      max_core_hours_period: Number(quota?.max_core_hours_period ?? 0),
      // 两个边界都在才填进日期选择器——只填一半会造出一个不存在的窗口
      period:
        quota?.period_start && quota.period_end
          ? [dayjs(quota.period_start), dayjs(quota.period_end)]
          : undefined,
    })
  }, [editing, editingView, form])

  async function handleSave() {
    if (!editing) {
      return
    }
    const values = await form.validateFields()
    // 周期窗口没被用户动过时原样带回——后端是整行覆盖，不带回就会抹掉已有窗口
    const periodStart = periodTouched
      ? values.period?.[0]
        ? values.period[0].toISOString()
        : null
      : originalPeriod.start
    const periodEnd = periodTouched
      ? values.period?.[1]
        ? values.period[1].toISOString()
        : null
      : originalPeriod.end
    try {
      await update.mutateAsync({
        max_concurrent_jobs: values.max_concurrent_jobs,
        max_cpu_cores: values.max_cpu_cores,
        max_gpu_count: values.max_gpu_count,
        max_mem_mb: values.max_mem_mb,
        max_storage_mb: values.max_storage_mb,
        max_core_hours_period: values.max_core_hours_period,
        period_start: periodStart,
        period_end: periodEnd,
      })
      message.success('配额已更新，改动已记入审计')
      setEditing(undefined)
      void overview.refetch()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '更新失败')
    }
  }

  const columns: ColumnsType<Schemas['TenantResponse']> = [
    {
      title: '租户',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => setEditing(record.id)}>{value}</a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 150,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '配置',
      key: 'configured',
      width: 100,
      render: (_, record) => {
        const view = views[record.id]
        if (!view) {
          return <Typography.Text type="secondary">—</Typography.Text>
        }
        return view.configured ? (
          <Tag color="blue">已配置</Tag>
        ) : (
          <Tag>未配置</Tag>
        )
      },
    },
    {
      title: '并发',
      key: 'concurrent',
      width: 130,
      align: 'right',
      render: (_, record) => <LimitCell view={views[record.id]} dimension="concurrent" />,
    },
    {
      title: 'CPU 核',
      key: 'cpu',
      width: 120,
      align: 'right',
      render: (_, record) => <LimitCell view={views[record.id]} dimension="cpu" />,
    },
    {
      title: 'GPU',
      key: 'gpu',
      width: 120,
      align: 'right',
      render: (_, record) => <LimitCell view={views[record.id]} dimension="gpu" />,
    },
    {
      title: '内存 (MB)',
      key: 'mem',
      width: 140,
      align: 'right',
      render: (_, record) => <LimitCell view={views[record.id]} dimension="mem" />,
    },
    {
      title: '存储 (MB)',
      key: 'storage',
      width: 140,
      align: 'right',
      render: (_, record) => <LimitCell view={views[record.id]} dimension="storage" />,
    },
    {
      title: '周期核时',
      key: 'core_hours',
      width: 130,
      align: 'right',
      render: (_, record) => <LimitCell view={views[record.id]} dimension="coreHours" />,
    },
    {
      title: '配额周期',
      key: 'period',
      width: 190,
      render: (_, record) => {
        const quota = views[record.id]?.quota
        if (!quota || (!quota.period_start && !quota.period_end)) {
          return <Typography.Text type="secondary" style={{ fontSize: 12 }}>不限周期</Typography.Text>
        }
        return (
          <span style={{ fontSize: 12 }}>
            {quota.period_start ?? '不限'} ~ {quota.period_end ?? '不限'}
          </span>
        )
      },
    },
    {
      title: '操作',
      key: 'actions',
      width: 90,
      render: (_, record) => (
        <Button
          type="link"
          size="small"
          icon={<EditOutlined />}
          onClick={() => setEditing(record.id)}
        >
          编辑
        </Button>
      ),
    },
  ]

  return (
    <Page
      title="配额管理"
      description="并发作业数、CPU、GPU、内存、存储与周期核时六个维度；0 表示不限。"
      actions={
        <Button icon={<ReloadOutlined />} onClick={() => void overview.refetch()}>
          刷新
        </Button>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="租户" value={tenantList.length} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="已配置配额" value={stats.configured} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="未配置" value={stats.unlimited} suffix="个" hint="默认并发 10，其余不限" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="已达上限"
            value={stats.atLimit}
            suffix="个"
            valueStyle={stats.atLimit > 0 ? { color: 'var(--danger)' } : undefined}
            hint="当前占用打满某一维度"
          />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          className="app-table"
          rowKey="id"
          size="middle"
          loading={tenants.isLoading || overview.isLoading}
          columns={columns}
          dataSource={tenantList}
          pagination={false}
          locale={{
            emptyText: (
              <EmptyState description={tenants.isLoading ? '加载中…' : '还没有租户'} />
            ),
          }}
        />
      </Card>

      <Drawer
        open={Boolean(editing)}
        onClose={() => {
          setEditing(undefined)
          if (linkedTenant) {
            const next = new URLSearchParams(params)
            next.delete('tenant')
            setParams(next, { replace: true })
          }
        }}
        width={520}
        title={editingTenant ? `编辑配额 · ${editingTenant.name}` : '编辑配额'}
        extra={
          <Button type="primary" onClick={() => void handleSave()}>
            保存
          </Button>
        }
      >
        {editing && !editingView?.configured ? (
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            该租户还没有配额记录，保存后会新建一条。
          </Typography.Paragraph>
        ) : null}
        <Form form={form} layout="vertical">
          <Form.Item name="max_concurrent_jobs" label="并发作业数">
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="max_cpu_cores" label="CPU 核数">
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="max_gpu_count" label="GPU 卡数">
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="max_mem_mb" label="内存 (MB)">
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="max_storage_mb" label="存储 (MB)">
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="max_core_hours_period" label="周期核时">
            <InputNumber style={{ width: '100%' }} min={0} step={0.5} />
          </Form.Item>
          <Form.Item
            name="period"
            label="配额周期"
            extra="留空表示不限周期；周期核时按窗口重算"
          >
            <DatePicker.RangePicker
              showTime
              style={{ width: '100%' }}
              onChange={() => setPeriodTouched(true)}
            />
          </Form.Item>
        </Form>
      </Drawer>
    </Page>
  )
}

/** 某维度是否打满——占用数据缺失时按"没打满"处理。 */
function isAtLimitTenant(view: TenantQuotaView): boolean {
  const { quota, usage } = view
  if (!quota || !usage) {
    return false
  }
  return (
    isAtLimit(usage.active_jobs, quota.max_concurrent_jobs) ||
    isAtLimit(usage.used_cpu_cores, quota.max_cpu_cores) ||
    isAtLimit(usage.used_gpu_count, quota.max_gpu_count) ||
    isAtLimit(usage.used_mem_mb, quota.max_mem_mb) ||
    isAtLimit(usage.used_core_hours_period, quota.max_core_hours_period)
  )
}

/** 单元格：显示"已用 / 上限"，上限为 0 表示不限。 */
function LimitCell({
  view,
  dimension,
}: {
  view: TenantQuotaView | undefined
  dimension: 'concurrent' | 'cpu' | 'gpu' | 'mem' | 'storage' | 'coreHours'
}) {
  if (!view || !view.quota) {
    return <Typography.Text type="secondary">—</Typography.Text>
  }
  const { quota, usage } = view
  const mapping = {
    concurrent: { limit: quota.max_concurrent_jobs, used: usage?.active_jobs ?? 0 },
    cpu: { limit: quota.max_cpu_cores, used: usage?.used_cpu_cores ?? 0 },
    gpu: { limit: quota.max_gpu_count, used: usage?.used_gpu_count ?? 0 },
    mem: { limit: quota.max_mem_mb, used: usage?.used_mem_mb ?? 0 },
    storage: { limit: quota.max_storage_mb, used: null },
    coreHours: {
      limit: quota.max_core_hours_period,
      used: usage?.used_core_hours_period ?? 0,
    },
  }[dimension]

  if (mapping.limit <= 0) {
    return (
      <Tooltip title="0 表示不限">
        <span className="tabular">不限</span>
      </Tooltip>
    )
  }
  const atLimit = mapping.used !== null && isAtLimit(mapping.used, mapping.limit)
  return (
    <span
      className="tabular"
      style={{ color: atLimit ? 'var(--danger)' : undefined }}
    >
      {mapping.used === null ? mapping.limit : `${mapping.used} / ${mapping.limit}`}
    </span>
  )
}
