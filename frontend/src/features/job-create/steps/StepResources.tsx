/**
 * Step4：资源规格与配额余量。
 *
 * **配额余量实时显示**——超限要在提交前就看见，
 * 而不是提交后被后端拒绝。
 */

import { Alert, Card, Col, Descriptions, Row, Space, Statistic } from 'antd'

import type { QuotaResponse } from '@/api/common'
import { ResourceSlider, type ResourceSpec } from '@/components/forms/ResourceSlider'

interface StepResourcesProps {
  value: ResourceSpec
  onChange: (value: ResourceSpec) => void
  quota: QuotaResponse | undefined
}

export function StepResources({ value, onChange, quota }: StepResourcesProps) {
  const cpuRemaining = quota?.remaining_cpu_cores
  const gpuRemaining = quota?.remaining_gpu_count
  const overCpu = cpuRemaining !== undefined && cpuRemaining !== null && value.cpu_cores > cpuRemaining
  const overGpu = gpuRemaining !== undefined && gpuRemaining !== null && value.gpu_count > gpuRemaining

  return (
    <Row gutter={16}>
      <Col span={14}>
        <Card size="small" title="资源规格">
          <ResourceSlider
            value={value}
            onChange={onChange}
            remaining={{
              cpu_cores: cpuRemaining ?? undefined,
              gpu_count: gpuRemaining ?? undefined,
            }}
          />
        </Card>
      </Col>
      <Col span={10}>
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          <Card size="small" title="配额余量">
            {quota ? (
              <Descriptions size="small" column={1}>
                <Descriptions.Item label="可提交并发">
                  {quota.remaining_concurrent_jobs ?? '—'}
                </Descriptions.Item>
                <Descriptions.Item label="CPU 核数">
                  {quota.remaining_cpu_cores ?? '—'}
                </Descriptions.Item>
                <Descriptions.Item label="GPU 卡数">
                  {quota.remaining_gpu_count ?? '—'}
                </Descriptions.Item>
                <Descriptions.Item label="周期核时已用">
                  {quota.used_core_hours_period ?? '—'}
                </Descriptions.Item>
              </Descriptions>
            ) : (
              <Statistic title="加载中" value="—" />
            )}
          </Card>
          {overCpu || overGpu ? (
            <Alert
              type="error"
              showIcon
              message="超出配额余量"
              description="把规格调低，或者等别的任务跑完腾出额度。"
            />
          ) : null}
        </Space>
      </Col>
    </Row>
  )
}
