/**
 * 新建工作流。
 *
 * **步骤是链式依赖**——不显式声明就是依赖上一个步骤。
 * 上游产物映射到下游输入是工作流唯一额外的能力，
 * 所以这一步要显式选"上游的哪个产物、喂给下游的哪个输入角色"。
 *
 * **定义在后端一次性校验**——步骤参数、依赖、上游引用有问题都当场拒掉，
 * 这里不自己猜规则。
 */

import { DeleteOutlined, PlusOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  Form,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useProjects } from '@/api/projects'
import { useTemplates } from '@/api/catalog'
import { useCreateWorkflow, type WorkflowStepDraft } from '@/api/workflows'
import { parseTemplateSpec } from '@/api/templateSpec'
import { Page } from '@/components/common/Page'
import { ParameterForm } from '@/components/forms/ParameterForm'

interface StepRow extends WorkflowStepDraft {
  key: string
}

interface CreateForm {
  project_id: string
  name?: string
}

export function WorkflowCreatePage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [form] = Form.useForm<CreateForm>()
  const projects = useProjects()
  const templates = useTemplates()
  const create = useCreateWorkflow()
  const [steps, setSteps] = useState<StepRow[]>([])
  /** 正在编辑参数的步骤——**按步骤单独传参**，参数按模板的 Schema 校验。 */
  const [paramStepKey, setParamStepKey] = useState<string | null>(null)
  const [paramForm] = Form.useForm()

  const templateOptions = useMemo(
    () =>
      (templates.data ?? []).map((template) => ({
        value: template.id,
        label: `${template.name} · v${template.version}`,
      })),
    [templates.data],
  )

  const addStep = () => {
    setSteps((previous) => [
      ...previous,
      {
        key: `step-${previous.length}`,
        index: previous.length,
        template_version_id: '',
        name: `步骤 ${previous.length}`,
        parameters: {},
        depends_on: previous.length > 0 ? [previous.length - 1] : [],
      },
    ])
  }

  const removeStep = (key: string) => {
    setSteps((previous) =>
      previous
        .filter((step) => step.key !== key)
        // **序号要重排**——序号就是依赖关系里的引用，
        // 删掉中间一步却不重排，后面的依赖就指错了
        .map((step, index) => ({
          ...step,
          index,
          depends_on: step.depends_on?.map((dep) => (dep > index ? dep - 1 : dep)).filter((dep) => dep >= 0),
        })),
    )
  }

  /** 打开某一步的参数表单——**先填上模板的默认值**，用户只改要改的。 */
  function openParameters(step: StepRow) {
    const template = (templates.data ?? []).find((item) => item.id === step.template_version_id)
    const spec = parseTemplateSpec(template?.spec)
    paramForm.setFieldsValue({ ...spec.defaults, ...(step.parameters ?? {}) })
    setParamStepKey(step.key)
  }

  function updateStep(key: string, patch: Partial<StepRow>) {
    setSteps((previous) =>
      previous.map((step) => (step.key === key ? { ...step, ...patch } : step)),
    )
  }

  async function handleSubmit() {
    const values = await form.validateFields()
    if (steps.length === 0) {
      message.warning('至少要有一个步骤')
      return
    }
    const incomplete = steps.find((step) => !step.template_version_id)
    if (incomplete) {
      message.warning('每个步骤都要选模板')
      return
    }
    try {
      const run = await create.mutateAsync({
        project_id: values.project_id,
        name: values.name,
        definition: {
          version: 1,
          steps: steps.map((step) => ({
            index: step.index,
            template_version_id: step.template_version_id,
            name: step.name,
            parameters: step.parameters ?? {},
            depends_on: step.depends_on,
          })),
        },
      })
      message.success('工作流已创建')
      navigate(`/workflows/${run.id}`)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  /** 正在编辑参数的那一步与它的模板 Schema。 */
  const paramStep = steps.find((step) => step.key === paramStepKey)
  const paramTemplate = (templates.data ?? []).find(
    (template) => template.id === paramStep?.template_version_id,
  )
  const paramSchema = parseTemplateSpec(paramTemplate?.spec).schema

  const columns: ColumnsType<StepRow> = [
    {
      title: '步骤',
      dataIndex: 'index',
      key: 'index',
      width: 70,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      width: 160,
      render: (value: string | undefined, record) => (
        <Input
          size="small"
          value={value}
          onChange={(event) => updateStep(record.key, { name: event.target.value })}
          placeholder="步骤名称"
        />
      ),
    },
    {
      title: '模板',
      dataIndex: 'template_version_id',
      key: 'template_version_id',
      render: (value: string, record) => (
        <Select
          size="small"
          style={{ width: '100%' }}
          value={value || undefined}
          placeholder="选择模板"
          options={templateOptions}
          onChange={(next: string) => updateStep(record.key, { template_version_id: next })}
        />
      ),
    },
    {
      title: '依赖',
      dataIndex: 'depends_on',
      key: 'depends_on',
      width: 180,
      render: (value: number[] | undefined, record) => (
        <Select
          size="small"
          mode="multiple"
          style={{ width: '100%' }}
          value={value ?? []}
          placeholder="默认链式"
          onChange={(next: number[]) => updateStep(record.key, { depends_on: next })}
          // **只能依赖序号更小的步骤**——否则就是环
          options={steps
            .filter((step) => step.index < record.index)
            .map((step) => ({ value: step.index, label: `步骤 ${step.index}` }))}
        />
      ),
    },
    {
      title: '参数',
      key: 'parameters',
      width: 130,
      render: (_, record) => {
        const count = Object.keys(record.parameters ?? {}).length
        return (
          <Button
            size="small"
            type="link"
            disabled={!record.template_version_id}
            onClick={() => openParameters(record)}
          >
            {count > 0 ? `已填 ${count} 项` : '设置参数'}
          </Button>
        )
      },
    },
    {
      title: '操作',
      key: 'actions',
      width: 60,
      align: 'center',
      render: (_, record) => (
        <Button
          type="text"
          danger
          size="small"
          icon={<DeleteOutlined />}
          onClick={() => removeStep(record.key)}
        />
      ),
    },
  ]

  return (
    <Page
      title="新建工作流"
      description="步骤按顺序编排；不显式声明依赖就是链式（每步等上一步）。"
      actions={
        <Space>
          <Button onClick={() => navigate('/workflows')}>取消</Button>
          <Button type="primary" loading={create.isPending} onClick={() => void handleSubmit()}>
            创建工作流
          </Button>
        </Space>
      }
    >
      <Card size="small" title="基本信息" className="app-card" style={{ marginBottom: 16 }}>
        <Form form={form} layout="inline" style={{ width: '100%' }}>
          <Form.Item
            name="project_id"
            label="项目"
            rules={[{ required: true, message: '请选择项目' }]}
            style={{ minWidth: 260 }}
          >
            <Select
              placeholder="选择项目"
              style={{ width: '100%' }}
              options={(projects.data?.items ?? []).map((project) => ({
                value: project.id,
                label: project.name,
              }))}
            />
          </Form.Item>
          <Form.Item name="name" label="名称" style={{ minWidth: 240 }}>
            <Input placeholder="留空自动命名" />
          </Form.Item>
        </Form>
      </Card>

      <Card
        size="small"
        title="步骤"
        className="app-card"
        extra={
          <Button size="small" icon={<PlusOutlined />} onClick={addStep}>
            添加步骤
          </Button>
        }
      >
        {steps.length === 0 ? (
          <div className="state-panel">
            <Typography.Paragraph type="secondary">
              还没有步骤——点「添加步骤」开始编排。
            </Typography.Paragraph>
            <Tag color="blue">提示：上游产物自动喂给下游输入</Tag>
          </div>
        ) : (
          <Table
            size="small"
            rowKey="key"
            columns={columns}
            dataSource={steps}
            pagination={false}
          />
        )}
      </Card>

      <Modal
        title={paramStep ? `步骤 ${paramStep.index} 的参数` : '步骤参数'}
        open={paramStepKey !== null}
        onCancel={() => setParamStepKey(null)}
        okText="保存"
        cancelText="取消"
        onOk={async () => {
          const values = await paramForm.validateFields()
          if (paramStepKey) {
            updateStep(paramStepKey, { parameters: values })
          }
          setParamStepKey(null)
        }}
      >
        <Form form={paramForm} layout="vertical">
          {Object.keys(paramSchema.properties ?? {}).length === 0 ? (
            <Typography.Text type="secondary">
              这个模板没有声明参数——直接用它自己带的默认值。
            </Typography.Text>
          ) : (
            <ParameterForm schema={paramSchema} />
          )}
        </Form>
      </Modal>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card size="small" className="app-card">
            <Typography.Paragraph type="secondary" style={{ fontSize: 13, marginBottom: 8 }}>
              <strong>怎么串：</strong>
              每一步跑完后，上一步的产物会自动成为下一步的输入。
              步骤参数、依赖关系与上游引用有问题时，创建会一次性报出全部问题。
            </Typography.Paragraph>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              需要给步骤单独传参时，先发布带参数 Schema 的模板——
              参数会按模板的 Schema 校验。
            </Typography.Text>
          </Card>
        </Col>
      </Row>
    </Page>
  )
}
