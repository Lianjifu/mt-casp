/**
 * Step3：参数与文件。
 *
 * 参数由模板的 JSON Schema 动态渲染；文件走预签名直传，
 * 上传完才有产物 ID——**只给角色不给产物 ID 的提交会被后端拒绝**。
 *
 * **参数表单是独立的 Form 实例**——向导的字段随步骤切换卸载，
 * 若共用一个 Form，切到下一步时未注册的字段就会从 `getFieldsValue()` 里消失，
 * 参数在提交前会丢。这里的值通过 `onValuesChange` 实时回传给父级。
 */

import { Alert, Card, Form, Space, Typography } from 'antd'
import { useEffect } from 'react'

import type { Schemas } from '@/api/client'
import { parseTemplateSpec } from '@/api/templateSpec'
import { FileUploader } from '@/components/files/FileUploader'
import { ParameterForm } from '@/components/forms/ParameterForm'
import type { DraftInput } from '@/store/jobDraft'

interface StepInputsProps {
  projectId: string | null
  template: Schemas['mtcasp__interfaces__api__schemas__TemplateResponse'] | undefined
  /** 角色 → 已上传文件 */
  inputs: Record<string, DraftInput>
  onInputsChange: (inputs: Record<string, DraftInput>) => void
  /** 已填参数——切出本步时回传 */
  parameters: Record<string, unknown>
  onParametersChange: (parameters: Record<string, unknown>) => void
}

export function StepInputs({
  projectId,
  template,
  inputs,
  onInputsChange,
  parameters,
  onParametersChange,
}: StepInputsProps) {
  const spec = parseTemplateSpec(template?.spec)
  const requiredInputs = spec.requiredInputs
  const [form] = Form.useForm()

  // 模板切换时重新灌默认值，并把当前值交给父级保管
  useEffect(() => {
    form.setFieldsValue(spec.defaults)
    onParametersChange({ ...spec.defaults, ...parameters })
    // 只在模板切换时重置——参数由用户在表单里改
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form, template?.id])

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card size="small" title="参数">
        <Form
          form={form}
          layout="vertical"
          onValuesChange={(_, all) => onParametersChange(all)}
        >
          <ParameterForm schema={spec.schema} />
        </Form>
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
