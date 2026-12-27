/**
 * 模板管理。
 *
 * **参数 Schema 用表单编辑**——直接写 JSON 容易漏引号，
 * 表单化能提前发现结构错误。
 *
 * **列表走 `/api/v1/templates`**——后端管理接口目前只有发布（POST），
 * 没有列表（GET）；这里借用目录侧的模板列表接口，
 * 它返回本租户可见的模板（公共 + 本租户私有），够用。
 * 代价是拿不到"其他租户的私有模板"，那是管理视角才会要的。
 */

import {
  App,
  Button,
  Card,
  Col,
  Drawer,
  Form,
  Input,
  InputNumber,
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
import { useQueries } from '@tanstack/react-query'

import { publishTemplate } from '@/api/admin'
import {
  fetchApplicationVersions,
  fetchTemplates,
  useApplicationVersions,
  useApplications,
  type TemplateResponse,
} from '@/api/catalog'
import { queryKeys } from '@/api/common'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface PublishForm {
  application_version_id: string
  name: string
  parameters: string
  required_inputs: string
  cpu_min: number
  cpu_max: number
}

/** 参数 Schema 的一项——JSON Schema 拆成可读的表格行。 */
interface ParamRow {
  name: string
  type: string
  required: boolean
  description?: string
  defaultValue?: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 从 spec 里取出参数表——空 Schema 返回空数组，不报错。 */
function parseParameters(spec: Record<string, unknown> | undefined): ParamRow[] {
  const schema = spec?.['parameters']
  if (!isRecord(schema)) {
    return []
  }
  const properties = schema['properties']
  if (!isRecord(properties)) {
    return []
  }
  const required = Array.isArray(schema['required'])
    ? (schema['required'] as unknown[]).map(String)
    : []
  return Object.entries(properties).map(([name, definition]) => {
    const def = isRecord(definition) ? definition : {}
    const type = def['type']
    return {
      name,
      type: Array.isArray(type) ? type.map(String).join(' | ') : String(type ?? '—'),
      required: required.includes(name),
      description: typeof def['description'] === 'string' ? def['description'] : undefined,
      defaultValue: def['default'] === undefined ? undefined : String(def['default']),
    }
  })
}

export function TemplatesPage() {
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<PublishForm>()
  const applications = useApplications()
  // 选中的软件单独存状态——Form 里的字段在 Modal 关闭时是未挂载的，
  // 直接读 form.getFieldValue() 拿不到值，还会触发 rc-field-form 的未连接告警。
  const [applicationId, setApplicationId] = useState<string | undefined>()
  const versions = useApplicationVersions(applicationId)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerTarget, setDrawerTarget] = useState<TemplateResponse | null>(null)

  const templateQueries = useQueries({
    queries: [
      {
        queryKey: queryKeys.templates(),
        queryFn: () => fetchTemplates(),
        staleTime: 60_000,
      },
    ],
  })
  const templates = useMemo(() => templateQueries[0]?.data ?? [], [templateQueries])
  const templateLoading = templateQueries[0]?.isLoading ?? false

  /**
   * 模板只带 `application_version_id`，不带软件名——
   * 这里把每个软件的版本列表拉一次，建立"版本 → 软件"的反查表。
   * 软件数量有限，比逐个模板再查一次便宜。
   */
  const versionQueries = useQueries({
    queries: (applications.data ?? []).map((application) => ({
      queryKey: queryKeys.applicationVersions(application.id),
      queryFn: () => fetchApplicationVersions(application.id),
      staleTime: 60_000,
    })),
  })

  const versionOwner = useMemo(() => {
    const map = new Map<string, { appName: string; version: string }>()
    ;(applications.data ?? []).forEach((application, index) => {
      for (const version of versionQueries[index]?.data ?? []) {
        map.set(version.id, { appName: application.name, version: version.version })
      }
    })
    return map
  }, [applications.data, versionQueries])

  const stats = useMemo(() => {
    const active = templates.filter((template) => template.is_active).length
    const withParams = templates.filter(
      (template) => parseParameters(template.spec).length > 0,
    ).length
    return { total: templates.length, active, inactive: templates.length - active, withParams }
  }, [templates])

  const columns: ColumnsType<TemplateResponse> = [
    {
      title: '模板',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{value}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
            {record.id.slice(0, 8)}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: '模板版本',
      dataIndex: 'version',
      key: 'version',
      width: 100,
      align: 'right',
      render: (value: number) => <span className="tabular">v{value}</span>,
    },
    {
      title: '所属软件',
      key: 'application',
      width: 200,
      render: (_, record) => {
        const owner = versionOwner.get(record.application_version_id)
        return owner ? `${owner.appName} · ${owner.version}` : '—'
      },
    },
    {
      title: '参数数',
      key: 'params',
      width: 90,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">{parseParameters(record.spec).length}</span>
      ),
    },
    {
      title: '状态',
      key: 'state',
      width: 100,
      render: (_, record) =>
        record.is_active ? <Tag color="green">启用</Tag> : <Tag>已停用</Tag>,
    },
    {
      title: '操作',
      key: 'actions',
      width: 110,
      render: (_, record) => (
        <Button
          type="link"
          size="small"
          onClick={() => {
            setDrawerTarget(record)
            setDrawerOpen(true)
          }}
        >
          查看 Schema
        </Button>
      ),
    },
  ]

  async function handlePublish() {
    const values = await form.validateFields()
    let parameters: unknown
    try {
      parameters = values.parameters ? JSON.parse(values.parameters) : {}
    } catch {
      message.error('参数 Schema 不是合法 JSON')
      return
    }
    try {
      await publishTemplate({
        application_version_id: values.application_version_id,
        name: values.name,
        spec: {
          parameters,
          required_inputs: values.required_inputs
            ? values.required_inputs.split(/[,，\s]+/).filter(Boolean)
            : [],
        },
        resource_policy: {
          cpu_cores: { min: values.cpu_min, max: values.cpu_max },
        },
      })
      message.success('模板已发布——发布后不可修改')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '发布失败')
    }
  }

  const drawerParams = drawerTarget ? parseParameters(drawerTarget.spec) : []

  return (
    <Page
      title="模板管理"
      description="模板是审批过的执行契约：参数 Schema、资源上下限与必需输入都在这里声明。"
      actions={
        <Button type="primary" onClick={() => setOpen(true)}>
          发布模板
        </Button>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="模板" value={stats.total} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="启用" value={stats.active} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="已停用" value={stats.inactive} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="带参数 Schema"
            value={stats.withParams}
            suffix="个"
            hint="已声明参数校验规则"
          />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          rowKey="id"
          size="small"
          loading={templateLoading}
          columns={columns}
          dataSource={templates}
          pagination={false}
          locale={{ emptyText: <EmptyState description="还没有已发布的模板" /> }}
        />
      </Card>

      <Drawer
        title={drawerTarget ? `${drawerTarget.name} 的参数 Schema` : '参数 Schema'}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        width={640}
      >
        {drawerTarget ? (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Card size="small" title="参数表" className="app-card">
              {drawerParams.length === 0 ? (
                <EmptyState description="该模板没有声明参数 Schema" />
              ) : (
                <Table
                  size="small"
                  rowKey="name"
                  pagination={false}
                  dataSource={drawerParams}
                  columns={[
                    { title: '参数', dataIndex: 'name', key: 'name', width: 140 },
                    { title: '类型', dataIndex: 'type', key: 'type', width: 100 },
                    {
                      title: '必填',
                      dataIndex: 'required',
                      key: 'required',
                      width: 70,
                      render: (value: boolean) =>
                        value ? <Tag color="orange">必填</Tag> : <Tag>可选</Tag>,
                    },
                    {
                      title: '说明',
                      dataIndex: 'description',
                      key: 'description',
                      render: (value: string | undefined, row) =>
                        value ?? (row.defaultValue ? `默认 ${row.defaultValue}` : '—'),
                    },
                  ]}
                />
              )}
            </Card>
            <Card size="small" title="原始 Schema" className="app-card">
              <pre className="log-viewer" style={{ margin: 0 }}>
                {JSON.stringify(drawerTarget.spec?.['parameters'] ?? {}, null, 2)}
              </pre>
            </Card>
          </Space>
        ) : null}
      </Drawer>

      <Modal
        open={open}
        title="发布模板"
        onCancel={() => setOpen(false)}
        onOk={() => void handlePublish()}
        okText="发布"
        cancelText="取消"
        width={640}
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item label="软件" required>
            <Select
              showSearch
              placeholder="选择软件"
              onChange={(value) => {
                setApplicationId(value)
                form.setFieldsValue({ application_version_id: undefined })
              }}
              options={(applications.data ?? []).map((application) => ({
                value: application.id,
                label: application.name,
              }))}
            />
          </Form.Item>
          <Form.Item name="application_version_id" label="软件版本" rules={[{ required: true }]}>
            <Select
              placeholder="选择版本"
              options={(versions.data ?? []).map((version) => ({
                value: version.id,
                label: version.version,
              }))}
            />
          </Form.Item>
          <Form.Item name="name" label="模板名" rules={[{ required: true }]}>
            <Input placeholder="例如：结构优化" />
          </Form.Item>
          <Form.Item
            name="parameters"
            label="参数 Schema (JSON)"
            extra="形如 {&quot;type&quot;:&quot;object&quot;,&quot;properties&quot;:{…},&quot;required&quot;:[…]}"
          >
            <Input.TextArea rows={6} placeholder='{"type":"object","properties":{}}' />
          </Form.Item>
          <Form.Item name="required_inputs" label="必需输入角色" extra="多个用逗号分隔">
            <Input placeholder="structure" />
          </Form.Item>
          <Space>
            <Form.Item name="cpu_min" label="CPU 下限" initialValue={1}>
              <InputNumber min={1} style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="cpu_max" label="CPU 上限" initialValue={64}>
              <InputNumber min={1} style={{ width: 140 }} />
            </Form.Item>
          </Space>
        </Form>
      </Modal>
    </Page>
  )
}
