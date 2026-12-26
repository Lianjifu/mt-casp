/**
 * Step3：参数与文件。
 *
 * 参数由模板的 JSON Schema 动态渲染；文件走预签名直传，
 * 上传完才有产物 ID——**只给角色不给产物 ID 的提交会被后端拒绝**。
 */

import { Alert, Card, Space, Typography } from 'antd'

import type { Schemas } from '@/api/client'
import { FileUploader } from '@/components/files/FileUploader'
import { ParameterForm, type ParameterSchema } from '@/components/forms/ParameterForm'
import type { DraftInput } from '@/store/jobDraft'

interface StepInputsProps {
  projectId: string | null
  template: Schemas['mtcasp__interfaces__api__schemas__TemplateResponse'] | undefined
  /** 角色 → 已上传文件 */
  inputs: Record<string, DraftInput>
  onInputsChange: (inputs: Record<string, DraftInput>) => void
}

export function StepInputs({ projectId, template, inputs, onInputsChange }: StepInputsProps) {
  const spec = (template?.spec ?? {}) as ParameterSchema & { required_inputs?: string[] }
  const requiredInputs = spec.required_inputs ?? []

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card size="small" title="参数">
        <ParameterForm schema={spec} />
      </Card>
      <Card size="small" title="输入文件">
        {projectId ? (
          <FileUploader
            projectId={projectId}
            value={inputs}
            onChange={onInputsChange}
            requiredRoles={requiredInputs}
          />
        ) : (
          <Alert type="warning" showIcon message="先选项目才能上传文件" />
        )}
      </Card>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        参数与输入文件会在提交前由平台再校验一次；这里填错，提交时也会被挡下。
      </Typography.Text>
    </Space>
  )
}
