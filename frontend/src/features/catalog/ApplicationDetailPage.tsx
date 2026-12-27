/**
 * 软件详情：版本、可用模板与「用此模板新建任务」。
 *
 * **模板的参数 Schema 要能读懂**——JSON Schema 直接贴出来没人看得下去，
 * 这里拆成"参数名 / 类型 / 必填 / 说明"的表格，
 * 原始 Schema 仍然保留在抽屉里，供排查用。
 */

import {
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Empty,
  Row,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import {
  useApplicationVersions,
  useApplications,
  useTemplates,
  type TemplateResponse,
} from '@/api/catalog'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

/** 参数 Schema 的一项。JSON Schema 的 properties 形状不固定，先窄化再渲染。 */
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

/** 把 JSON Schema 的 properties 拆成可读的表格行。 */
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
    ? (schema['required'] as unknown[]).map((item) => String(item))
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

/** 资源策略里的核数上下限。 */
function parseCpuRange(policy: Record<string, unknown> | undefined): string {
  const cpu = policy?.['cpu_cores']
  if (!isRecord(cpu)) {
    return '—'
  }
  const min = cpu['min']
  const max = cpu['max']
  if (min === undefined && max === undefined) {
    return '—'
  }
  return `${min ?? '—'} ~ ${max ?? '—'} 核`
}

/** 入口参数——一条条列出来，别拼成一行看不清。 */
function parseEntryArguments(spec: Record<string, unknown> | undefined): string[] {
  const args = spec?.['entry_arguments']
  return Array.isArray(args) ? args.map((item) => String(item)) : []
}

export function ApplicationDetailPage() {
  const { applicationId = '' } = useParams()
  const navigate = useNavigate()
  const applications = useApplications()
  const versions = useApplicationVersions(applicationId)
  const templates = useTemplates(applicationId)
  const [schemaOpen, setSchemaOpen] = useState(false)
  const [schemaTarget, setSchemaTarget] = useState<TemplateResponse | null>(null)

  const application = (applications.data ?? []).find((item) => item.id === applicationId)

  const versionItems = useMemo(() => versions.data ?? [], [versions.data])
  const templateItems = useMemo(() => templates.data ?? [], [templates.data])

  const activeTemplates = templateItems.filter((template) => template.is_active)

  const versionColumns: ColumnsType<(typeof versionItems)[number]> = [
    { title: '版本', dataIndex: 'version', key: 'version', width: 120 },
    { title: '模块', dataIndex: 'module_name', key: 'module_name' },
    {
      title: '镜像',
      dataIndex: 'container_image',
      key: 'container_image',
      render: (value: string | null) => value ?? '—',
    },
    {
      title: '解析器',
      dataIndex: 'parser_key',
      key: 'parser_key',
      width: 140,
      render: (value: string | null) => value ?? '—',
    },
    {
      title: '资源边界',
      dataIndex: 'resource_bounds',
      key: 'resource_bounds',
      width: 160,
      render: (value: Record<string, unknown> | undefined) =>
        value && Object.keys(value).length > 0 ? JSON.stringify(value) : '—',
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 90,
      render: (value: boolean) => (value ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>),
    },
  ]

  function openSchema(template: TemplateResponse) {
    setSchemaTarget(template)
    setSchemaOpen(true)
  }

  return (
    <Page
      title={application?.name ?? '软件详情'}
      description={
        application
          ? `${application.category}${application.vendor ? ` · ${application.vendor}` : ''}`
          : '加载中…'
      }
      actions={
        application && !application.licensed ? <Tag color="orange">当前租户未授权</Tag> : null
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="版本" value={versionItems.length} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="模板" value={templateItems.length} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="可用模板" value={activeTemplates.length} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="许可类型" value={application?.license_type ?? '—'} />
        </Col>
      </Row>

      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Card title="版本" size="small" className="app-card">
          <Table
            size="small"
            rowKey="id"
            loading={versions.isLoading}
            columns={versionColumns}
            dataSource={versionItems}
            pagination={false}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无版本" /> }}
          />
        </Card>

        <Card title="可用模板" size="small" className="app-card">
          {templateItems.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该软件还没有发布模板" />
          ) : (
            <Space direction="vertical" style={{ width: '100%' }}>
              {templateItems.map((template) => {
                const params = parseParameters(template.spec)
                const entryArgs = parseEntryArguments(template.spec)
                const cpuRange = parseCpuRange(template.resource_policy)
                return (
                  <div
                    key={template.id}
                    style={{
                      padding: '12px 0',
                      borderBottom: '1px solid var(--border-subtle)',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: 12,
                        flexWrap: 'wrap',
                      }}
                    >
                      <Space size={6} wrap>
                        <Typography.Text strong>{template.name}</Typography.Text>
                        <Tag>v{template.version}</Tag>
                        {template.is_active ? null : <Tag>已停用</Tag>}
                        <Tag>{params.length} 个参数</Tag>
                        <Tag>核数 {cpuRange}</Tag>
                      </Space>
                      <Space>
                        <Button size="small" onClick={() => openSchema(template)}>
                          参数说明
                        </Button>
                        <Button
                          type="primary"
                          size="small"
                          disabled={
                            !template.is_active || (application ? !application.licensed : true)
                          }
                          onClick={() =>
                            navigate(`/jobs/new?templateVersionId=${template.id}`)
                          }
                        >
                          用此模板新建任务
                        </Button>
                      </Space>
                    </div>
                    {entryArgs.length > 0 ? (
                      <div style={{ marginTop: 6 }}>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          入口参数：
                        </Typography.Text>
                        <Typography.Text style={{ fontSize: 12 }}>
                          <code>{entryArgs.join(' ')}</code>
                        </Typography.Text>
                      </div>
                    ) : null}
                  </div>
                )
              })}
            </Space>
          )}
        </Card>

        <Card size="small" title="许可" className="app-card">
          <Descriptions size="small" column={1}>
            <Descriptions.Item label="许可类型">
              {application?.license_type ?? '—'}
            </Descriptions.Item>
            <Descriptions.Item label="许可说明">
              {application?.license_note ?? '—'}
            </Descriptions.Item>
            <Descriptions.Item label="当前租户授权">
              {application ? (
                application.licensed ? (
                  <Tag color="green">已授权</Tag>
                ) : (
                  <Tag color="orange">未授权</Tag>
                )
              ) : (
                '—'
              )}
            </Descriptions.Item>
          </Descriptions>
        </Card>
      </Space>

      <Drawer
        title={schemaTarget ? `${schemaTarget.name} 的参数` : '参数说明'}
        open={schemaOpen}
        onClose={() => setSchemaOpen(false)}
        width={640}
      >
        {schemaTarget ? (
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Card size="small" title="参数表" className="app-card">
              {parseParameters(schemaTarget.spec).length === 0 ? (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="该模板没有声明参数 Schema"
                />
              ) : (
                <Table
                  size="small"
                  rowKey="name"
                  pagination={false}
                  dataSource={parseParameters(schemaTarget.spec)}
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
            <Card size="small" title="资源策略" className="app-card">
              <Descriptions size="small" column={1}>
                <Descriptions.Item label="核数范围">
                  {parseCpuRange(schemaTarget.resource_policy)}
                </Descriptions.Item>
                <Descriptions.Item label="入口参数">
                  {parseEntryArguments(schemaTarget.spec).join(' ') || '—'}
                </Descriptions.Item>
              </Descriptions>
            </Card>
            <Card size="small" title="原始参数 Schema" className="app-card">
              <pre className="log-viewer" style={{ margin: 0 }}>
                {JSON.stringify(schemaTarget.spec?.['parameters'] ?? {}, null, 2)}
              </pre>
            </Card>
          </Space>
        ) : null}
      </Drawer>
    </Page>
  )
}
