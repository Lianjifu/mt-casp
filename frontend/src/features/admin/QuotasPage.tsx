/** 配额管理：按租户设置六个维度的上限。 */

import { App, Button, Card, Form, InputNumber, Select, Space } from 'antd'
import { useEffect, useState } from 'react'

import { useAdminQuota, useTenants, useUpdateAdminQuota } from '@/api/admin'
import { PageHeader } from '@/components/common/PageHeader'

interface QuotaForm {
  max_concurrent_jobs: number
  max_cpu_cores: number
  max_gpu_count: number
  max_mem_mb: number
  max_storage_mb: number
  max_core_hours_period: number
}

export function QuotasPage() {
  const { message } = App.useApp()
  const [form] = Form.useForm<QuotaForm>()
  const [tenantId, setTenantId] = useState<string | undefined>()
  const tenants = useTenants()
  const quota = useAdminQuota(tenantId)
  const update = useUpdateAdminQuota(tenantId ?? '')

  // 未配置过的租户后端返回 404——这里当成「全 0（不限）」处理
  useEffect(() => {
    if (quota.isSuccess) {
      form.setFieldsValue({
        max_concurrent_jobs: quota.data?.max_concurrent_jobs ?? 0,
        max_cpu_cores: quota.data?.max_cpu_cores ?? 0,
        max_gpu_count: quota.data?.max_gpu_count ?? 0,
        max_mem_mb: quota.data?.max_mem_mb ?? 0,
        max_storage_mb: quota.data?.max_storage_mb ?? 0,
        max_core_hours_period: Number(quota.data?.max_core_hours_period ?? 0),
      })
    }
  }, [quota.data, quota.isSuccess, form])

  async function handleSave() {
    const values = await form.validateFields()
    if (!tenantId) {
      return
    }
    try {
      await update.mutateAsync(values)
      message.success('配额已更新，改动已记入审计')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '更新失败')
    }
  }

  return (
    <Card>
      <PageHeader
        title="配额管理"
        description="并发任务数、CPU、GPU、内存、存储与周期核时六个维度；0 表示不限。"
        extra={
          <Space>
            <Select
              placeholder="选择租户"
              style={{ minWidth: 220 }}
              value={tenantId}
              onChange={setTenantId}
              options={(tenants.data ?? []).map((tenant) => ({
                value: tenant.id,
                label: tenant.name,
              }))}
            />
            <Button
              type="primary"
              disabled={!tenantId}
              loading={update.isPending}
              onClick={() => void handleSave()}
            >
              保存
            </Button>
          </Space>
        }
      />
      {tenantId ? (
        <Form form={form} layout="vertical" style={{ maxWidth: 520 }}>
          <Form.Item name="max_concurrent_jobs" label="并发任务数">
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
        </Form>
      ) : (
        <p style={{ color: '#999' }}>先选一个租户。</p>
      )}
    </Card>
  )
}
