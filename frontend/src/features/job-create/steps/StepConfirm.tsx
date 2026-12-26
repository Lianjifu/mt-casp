/** Step5：确认与提交。 */

import { Alert, Card, Descriptions, Space, Typography } from 'antd'

import type { QuotaResponse } from '@/api/common'
import type { ResourceSpec } from '@/components/forms/ResourceSlider'

export interface ConfirmSummary {
  projectName: string
  templateName: string
  templateVersion: number
  applicationVersionId: string
  parameters: Record<string, unknown>
  inputs: { role: string; filename: string }[]
  resource: ResourceSpec
  quota: QuotaResponse | undefined
}

export function StepConfirm({ summary }: { summary: ConfirmSummary }) {
  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card size="small" title="提交确认">
        <Descriptions size="small" column={2} bordered>
          <Descriptions.Item label="项目">{summary.projectName}</Descriptions.Item>
          <Descriptions.Item label="模板">
            {summary.templateName} v{summary.templateVersion}
          </Descriptions.Item>
          <Descriptions.Item label="软件版本" span={2}>
            <Typography.Text code>{summary.applicationVersionId}</Typography.Text>
          </Descriptions.Item>
          <Descriptions.Item label="CPU 核数">{summary.resource.cpu_cores}</Descriptions.Item>
          <Descriptions.Item label="内存 (MB)">{summary.resource.mem_mb}</Descriptions.Item>
          <Descriptions.Item label="GPU 卡数">{summary.resource.gpu_count}</Descriptions.Item>
          <Descriptions.Item label="最长运行 (秒)">
            {summary.resource.max_runtime_seconds}
          </Descriptions.Item>
          <Descriptions.Item label="输入文件" span={2}>
            {summary.inputs.length > 0
              ? summary.inputs.map((item) => `${item.role}（${item.filename}）`).join('、')
              : '无'}
          </Descriptions.Item>
        </Descriptions>
      </Card>
      <Card size="small" title="关键参数">
        {Object.keys(summary.parameters).length === 0 ? (
          <Typography.Text type="secondary">该模板没有参数</Typography.Text>
        ) : (
          <Descriptions size="small" column={2} bordered>
            {Object.entries(summary.parameters).map(([key, value]) => (
              <Descriptions.Item key={key} label={key}>
                {value === null || value === undefined
                  ? '—'
                  : typeof value === 'object'
                    ? JSON.stringify(value)
                    : String(value)}
              </Descriptions.Item>
            ))}
          </Descriptions>
        )}
      </Card>
      <Alert
        type="info"
        showIcon
        message="提交后不能直接改参数"
        description="参数错了只能取消后重新提交；同一个幂等键重复提交不会产生第二个任务。"
      />
    </Space>
  )
}
