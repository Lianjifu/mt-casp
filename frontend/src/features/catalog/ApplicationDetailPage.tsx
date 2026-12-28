/**
 * 软件详情：版本、可用模板与「用此模板新建作业」。
 *
 * **模板的参数 Schema 要能读懂**——JSON Schema 直接贴出来没人看得下去，
 * 这里拆成"参数名 / 类型 / 必填 / 说明"的表格，
 * 原始 Schema 仍然保留在抽屉里，供排查用。
 *
 * **模板用卡片列，不挤成一列表格**——一个软件下面通常有几种用法，
 * 每种用法（模板）该有自己的名字、参数与资源范围，摆成卡片更好比。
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
import { categoryStyle, licenseTypeLabel } from './catalogMeta'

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

/**
 * 资源边界——JSON 字符串没人爱看，
 * 拆成"核 1~32 / 内存 1~64 GB"这样的句子。
 */
function formatResourceBounds(bounds: Record<string, unknown> | undefined): string {
  if (!bounds || Object.keys(bounds).length === 0) {
    return '—'
  }
  const parts: string[] = []
  const cpu = bounds['cpu_cores']
  if (isRecord(cpu)) {
    parts.push(`核 ${cpu['min'] ?? '—'}~${cpu['max'] ?? '—'}`)
  }
  const mem = bounds['mem_mb']
  if (isRecord(mem)) {
    const min = Number(mem['min'] ?? 0)
    const max = Number(mem['max'] ?? 0)
    parts.push(`内存 ${min ? Math.round(min / 1024) : '—'}~${max ? Math.round(max / 1024) : '—'} GB`)
  }
  const gpu = bounds['gpu_count']
  if (isRecord(gpu)) {
    parts.push(`GPU ${gpu['min'] ?? '—'}~${gpu['max'] ?? '—'}`)
  }
  return parts.length > 0 ? parts.join(' · ') : JSON.stringify(bounds)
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
      width: 220,
      render: (value: Record<string, unknown> | undefined) => formatResourceBounds(value),
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 90,
      render: (value: boolean) =>
        value ? <Tag color="success">启用</Tag> : <Tag color="default">停用</Tag>,
    },
  ]

  function openSchema(template: TemplateResponse) {
    setSchemaTarget(template)
    setSchemaOpen(true)
  }

  const style = categoryStyle(application?.category)
  const licensed = application?.licensed ?? false

  return (
    <Page
      title={application?.name ?? '软件详情'}
      description={
        application
          ? `${application.category}${application.vendor ? ` · ${application.vendor}` : ''}`
          : '加载中…'
      }
      actions={
        application ? (
          licensed ? (
            <Tag color="success">已授权</Tag>
          ) : (
            <Tag color="warning">当前租户未授权</Tag>
          )
        ) : null
      }
    >
      {application ? (
        <div className="sw-hero">
          <div className="sw-hero__cover" style={{ background: style.color }}>
            {style.icon}
          </div>
          <div className="sw-hero__main">
            <div className="sw-hero__name">{application.name}</div>
            <div className="sw-hero__meta">
              {application.vendor ?? '—'} · {licenseTypeLabel(application.license_type)}
              {application.license_note ? ` · ${application.license_note}` : ''}
            </div>
          </div>
        </div>
      ) : null}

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
          <StatCard title="许可类型" value={licenseTypeLabel(application?.license_type)} />
        </Col>
      </Row>

      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Card title="可用模板" size="small" className="app-card">
          {templateItems.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该软件还没有发布模板" />
          ) : (
            <div className="tpl-grid">
              {templateItems.map((template) => {
                const params = parseParameters(template.spec)
                const entryArgs = parseEntryArguments(template.spec)
                const cpuRange = parseCpuRange(template.resource_policy)
                const disabled = !template.is_active || !licensed
                return (
                  <div key={template.id} className="tpl-card">
                    <div className="tpl-card__head">
                      <div>
                        <div className="tpl-card__name">{template.name}</div>
                        <div className="tpl-card__meta">
                          v{template.version} · {params.length} 个参数 · 核数 {cpuRange}
                        </div>
                      </div>
                      <div className="tpl-card__tags">
                        {template.is_active ? (
                          <Tag color="success">可用</Tag>
                        ) : (
                          <Tag color="default">已停用</Tag>
                        )}
                        {!licensed ? <Tag color="warning">未授权</Tag> : null}
                      </div>
                    </div>
                    <div className="tpl-card__params">
                      {params.length === 0 ? (
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          无参数
                        </Typography.Text>
                      ) : (
                        params.map((param) => (
                          <Tag key={param.name} className="tpl-card__param">
                            {param.name}
                            {param.required ? ' *' : ''}
                          </Tag>
                        ))
                      )}
                    </div>
                    {entryArgs.length > 0 ? (
                      <div className="tpl-card__entry">
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          入口参数：
                        </Typography.Text>
                        <Typography.Text style={{ fontSize: 12 }}>
                          <code>{entryArgs.join(' ')}</code>
                        </Typography.Text>
                      </div>
                    ) : null}
                    <div className="tpl-card__actions">
                      <Button size="small" onClick={() => openSchema(template)}>
                        参数说明
                      </Button>
                      <Button
                        type="primary"
                        size="small"
                        disabled={disabled}
                        onClick={() => navigate(`/jobs/new?templateVersionId=${template.id}`)}
                      >
                        用此模板新建作业
                      </Button>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </Card>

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

        <Card size="small" title="许可" className="app-card">
          <Descriptions size="small" column={1}>
            <Descriptions.Item label="许可类型">
              {licenseTypeLabel(application?.license_type)}
            </Descriptions.Item>
            <Descriptions.Item label="许可说明">
              {application?.license_note ?? '—'}
            </Descriptions.Item>
            <Descriptions.Item label="当前租户授权">
              {application ? (
                licensed ? (
                  <Tag color="success">已授权</Tag>
                ) : (
                  <Tag color="warning">未授权</Tag>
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
                        value ? <Tag color="warning">必填</Tag> : <Tag>可选</Tag>,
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
