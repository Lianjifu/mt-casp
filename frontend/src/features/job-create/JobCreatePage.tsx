/**
 * 任务创建向导（五步）。
 *
 * **草稿存 Zustand + localStorage**——填了一半被叫走，回来不用重填；
 * 幂等键也存草稿里，网络重试复用同一个键，不会重复提交。
 *
 * 错误按错误码分流：配额不足回 Step4，参数不合法回 Step3，
 * 幂等冲突给出"查看已有任务"的入口。
 */

import { App, Button, Card, Form, Steps, Typography } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { useTemplate } from '@/api/catalog'
import { useQuotas } from '@/api/quotas'
import { useSubmitJob } from '@/api/jobs'
import { useProjects } from '@/api/projects'
import { PageHeader } from '@/components/common/PageHeader'
import { type ResourceSpec } from '@/components/forms/ResourceSlider'
import { useJobDraftStore } from '@/store/jobDraft'
import { StepConfirm, type ConfirmSummary } from './steps/StepConfirm'
import { StepInputs } from './steps/StepInputs'
import { StepProject } from './steps/StepProject'
import { StepResources } from './steps/StepResources'
import { StepTemplate } from './steps/StepTemplate'

const DEFAULT_RESOURCE: ResourceSpec = {
  cpu_cores: 4,
  mem_mb: 8192,
  gpu_count: 0,
  max_runtime_seconds: 3600,
}

export function JobCreatePage() {
  const [form] = Form.useForm()
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [params] = useSearchParams()
  const [step, setStep] = useState(0)
  const [resource, setResource] = useState<ResourceSpec>(DEFAULT_RESOURCE)

  const draft = useJobDraftStore((state) => state.draft)
  const setDraft = useJobDraftStore((state) => state.setDraft)
  const resetDraft = useJobDraftStore((state) => state.resetDraft)

  const projects = useProjects()
  const template = useTemplate(draft.templateVersionId ?? undefined)
  const quotas = useQuotas()
  const submit = useSubmitJob()

  const templateIdFromUrl = params.get('templateVersionId')
  useEffect(() => {
    if (templateIdFromUrl && templateIdFromUrl !== draft.templateVersionId) {
      setDraft({ templateVersionId: templateIdFromUrl })
      setStep(2)
    }
    // 只在首次带参进入时生效
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [templateIdFromUrl])

  const project = useMemo(
    () => (projects.data?.items ?? []).find((item) => item.id === draft.projectId),
    [projects.data, draft.projectId],
  )

  const spec = (template.data?.spec ?? {}) as {
    properties?: Record<string, unknown>
    required_inputs?: string[]
  }
  const requiredInputs = spec.required_inputs ?? []

  const inputsList = Object.entries(draft.inputs).map(([role, file]) => ({
    role,
    filename: file.filename,
  }))

  const missingInputs = requiredInputs.filter((role) => !draft.inputs[role])

  async function handleSubmit() {
    const values = form.getFieldsValue()
    const payload = {
      project_id: draft.projectId as string,
      template_version_id: draft.templateVersionId as string,
      parameters: values,
      resource_request: {
        cpu_cores: resource.cpu_cores,
        mem_mb: resource.mem_mb,
        gpu_count: resource.gpu_count,
        max_runtime_seconds: resource.max_runtime_seconds,
      },
      inputs: Object.entries(draft.inputs).map(([role, file]) => ({
        role,
        artifact_id: file.artifactId,
        filename: file.filename,
      })),
      name: draft.name ?? undefined,
      priority: draft.priority,
      idempotency_key: draft.idempotencyKey,
    }
    try {
      const result = await submit.mutateAsync(payload)
      message.success(result.idempotent_replay ? '命中幂等键，返回已有任务' : '任务已提交')
      resetDraft()
      navigate(`/jobs/${result.id}`)
    } catch (error) {
      handleSubmitError(error)
    }
  }

  /** 错误按错误码分流——回到出问题的步骤，比弹一个红框有用。 */
  function handleSubmitError(error: unknown) {
    if (!(error instanceof ApiError)) {
      message.error('提交失败，请稍后再试')
      return
    }
    if (error.code === 'QUOTA_EXCEEDED') {
      setStep(3)
      message.error('配额不足——请调整资源规格')
      return
    }
    if (error.code === 'VALIDATION_ERROR') {
      const issues = error.details['issues']
      if (Array.isArray(issues) && issues.length > 0) {
        setStep(2)
        message.error('参数或输入文件不满足模板要求')
        return
      }
      setStep(2)
      message.error(error.message)
      return
    }
    if (error.code === 'IDEMPOTENCY_KEY_CONFLICT') {
      message.error('同一幂等键对应的内容与已有任务不一致')
      return
    }
    message.error(error.message)
  }

  const summary: ConfirmSummary = {
    projectName: project?.name ?? '—',
    templateName: template.data?.name ?? '—',
    templateVersion: template.data?.version ?? 0,
    applicationVersionId: template.data?.application_version_id ?? '—',
    parameters: (form.getFieldsValue() ?? {}) as Record<string, unknown>,
    inputs: inputsList,
    resource,
    quota: quotas.data,
  }

  const canNext =
    (step === 0 && Boolean(draft.projectId)) ||
    (step === 1 && Boolean(draft.templateVersionId)) ||
    (step === 2 && missingInputs.length === 0)

  return (
    <>
      <PageHeader
        title="新建任务"
        description="五步走完即提交；草稿自动保存，刷新不丢。"
        extra={
          <Button
            onClick={() => {
              resetDraft()
              form.resetFields()
              setResource(DEFAULT_RESOURCE)
              setStep(0)
            }}
          >
            清空草稿
          </Button>
        }
      />
      <Card>
        <Steps
          current={step}
          onChange={(next) => setStep(next)}
          items={[
            { title: '选择项目' },
            { title: '软件与模板' },
            { title: '参数与文件' },
            { title: '资源规格' },
            { title: '确认提交' },
          ]}
          style={{ marginBottom: 24 }}
        />
        <Form form={form} layout="vertical">
          {step === 0 ? (
            <StepProject
              value={draft.projectId}
              onChange={(projectId) => setDraft({ projectId })}
            />
          ) : null}
          {step === 1 ? (
            <StepTemplate
              value={draft.templateVersionId}
              onChange={(templateVersionId) => setDraft({ templateVersionId })}
            />
          ) : null}
          {step === 2 ? (
            <StepInputs
              projectId={draft.projectId}
              template={template.data}
              inputs={draft.inputs}
              onInputsChange={(inputs) => setDraft({ inputs })}
            />
          ) : null}
          {step === 3 ? (
            <StepResources
              value={resource}
              onChange={setResource}
              quota={quotas.data}
            />
          ) : null}
          {step === 4 ? <StepConfirm summary={summary} /> : null}
        </Form>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 24 }}>
          <Button disabled={step === 0} onClick={() => setStep((value) => Math.max(0, value - 1))}>
            上一步
          </Button>
          {step < 4 ? (
            <Button type="primary" disabled={!canNext} onClick={() => setStep((value) => value + 1)}>
              下一步
            </Button>
          ) : (
            <Button type="primary" loading={submit.isPending} onClick={() => void handleSubmit()}>
              提交任务
            </Button>
          )}
        </div>
        {step === 2 && missingInputs.length > 0 ? (
          <Typography.Paragraph type="warning" style={{ marginTop: 12, marginBottom: 0 }}>
            还缺必填输入：{missingInputs.join('、')}
          </Typography.Paragraph>
        ) : null}
      </Card>
    </>
  )
}
