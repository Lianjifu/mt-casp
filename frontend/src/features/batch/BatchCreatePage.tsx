/**
 * 创建批次。
 *
 * **参数集在客户端展开成笛卡尔积**——后端收的是展开后的分片列表
 * （`{index, parameters, resource_request}`），只认序号唯一。
 *
 * 「结构集合」模式（每个分片一份输入文件）后端暂不支持：
 * 批次的输入文件是**全部分片共用**的（`batches.inputs`），
 * 所以这里只提供参数网格与参数文件两种来源。
 */

import { DeleteOutlined, PlusOutlined, UploadOutlined } from '@ant-design/icons'
import {
  App,
  AutoComplete,
  Button,
  Card,
  Col,
  Form,
  Input,
  InputNumber,
  Radio,
  Row,
  Select,
  Space,
  Table,
  Typography,
  Upload,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import type { UploadFile } from 'antd/es/upload/interface'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { Schemas } from '@/api/client'
import { useCreateBatch } from '@/api/batches'
import { useTemplates } from '@/api/catalog'
import { useProjects } from '@/api/projects'
import { parseTemplateSpec } from '@/api/templateSpec'
import type { PropertySchema } from '@/components/forms/ParameterForm'
import { FileUploader } from '@/components/files/FileUploader'
import { ResourceSlider, type ResourceSpec } from '@/components/forms/ResourceSlider'
import { PageHeader } from '@/components/common/PageHeader'
import type { DraftInput } from '@/store/jobDraft'

interface Dimension {
  key: string
  values: string[]
}

interface ShardPreview {
  index: number
  parameters: Record<string, unknown>
}

/**
 * 按 JSON Schema 的类型把字符串取值转成真值。
 *
 * **网格输入的取值都是字符串**——模板声明 `integer` 时后端会按 JSON Schema
 * 校验，`"100"` 不是 integer 会被挡下。这里按 schema 转一次。
 */
function coerce(value: string, schema: PropertySchema | undefined): unknown {
  if (!schema) {
    return value
  }
  const type = schema.type ?? 'string'
  if (type === 'integer') {
    const parsed = Number.parseInt(value, 10)
    return Number.isNaN(parsed) ? value : parsed
  }
  if (type === 'number') {
    const parsed = Number.parseFloat(value)
    return Number.isNaN(parsed) ? value : parsed
  }
  if (type === 'boolean') {
    return value === 'true' || value === '1'
  }
  return value
}

/** 笛卡尔积：每个维度一行，展开成参数组。 */
function expand(
  dimensions: Dimension[],
  properties: Record<string, PropertySchema>,
): ShardPreview[] {
  if (dimensions.length === 0) {
    return []
  }
  let result: Record<string, unknown>[] = [{}]
  for (const dimension of dimensions) {
    const next: Record<string, unknown>[] = []
    for (const partial of result) {
      for (const value of dimension.values) {
        next.push({
          ...partial,
          [dimension.key]: coerce(value, properties[dimension.key]),
        })
      }
    }
    result = next
  }
  return result.map((parameters, index) => ({ index, parameters }))
}

/** 解析 CSV / JSONL 参数文件。 */
function parseParameterFile(text: string, filename: string): ShardPreview[] {
  const trimmed = text.trim()
  if (!trimmed) {
    return []
  }
  if (filename.endsWith('.jsonl') || trimmed.startsWith('{')) {
    return trimmed
      .split('\n')
      .filter((line) => line.trim())
      .map((line, index) => ({
        index,
        parameters: JSON.parse(line) as Record<string, unknown>,
      }))
  }
  const lines = trimmed.split('\n')
  const header = lines[0]?.split(',').map((item) => item.trim()) ?? []
  return lines.slice(1).map((line, index) => {
    const cells = line.split(',').map((item) => item.trim())
    const parameters: Record<string, unknown> = {}
    header.forEach((name, column) => {
      parameters[name] = cells[column] ?? ''
    })
    return { index, parameters }
  })
}

export function BatchCreatePage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const projects = useProjects()
  const templates = useTemplates()
  const createBatch = useCreateBatch()

  const [mode, setMode] = useState<'grid' | 'file'>('grid')
  const [projectId, setProjectId] = useState<string | null>(null)
  const [templateVersionId, setTemplateVersionId] = useState<string | null>(null)
  const [dimensions, setDimensions] = useState<Dimension[]>([{ key: '', values: [] }])
  const [fileShards, setFileShards] = useState<ShardPreview[]>([])
  const [inputs, setInputs] = useState<Record<string, DraftInput>>({})
  /** 每个分片的资源规格——**不给规格，分片排不进队列**。 */
  const [resources, setResources] = useState<ResourceSpec>({
    cpu_cores: 2,
    mem_mb: 4096,
    gpu_count: 0,
    max_runtime_seconds: 3600,
  })

  const template = (templates.data ?? []).find((item) => item.id === templateVersionId)
  const spec = parseTemplateSpec(template?.spec)
  const requiredInputs = spec.requiredInputs
  const properties = useMemo(() => spec.schema.properties ?? {}, [spec])

  /** 模板声明过的参数——**照着填就不会填错名字**。 */
  const parameterOptions = useMemo(
    () =>
      Object.entries(properties).map(([name, schema]) => ({
        value: name,
        label: schema.title ? `${name} · ${schema.title}` : name,
      })),
    [properties],
  )

  const shards = useMemo(
    () =>
      mode === 'grid'
        ? expand(
            dimensions.filter((item) => item.key && item.values.length > 0),
            properties,
          )
        : fileShards,
    [mode, dimensions, fileShards, properties],
  )

  async function handleFileUpload(file: UploadFile) {
    const raw = file.originFileObj
    if (!raw) {
      return
    }
    const text = await raw.text()
    try {
      const parsed = parseParameterFile(text, raw.name)
      setFileShards(parsed)
      message.success(`已解析 ${parsed.length} 组参数`)
    } catch {
      message.error('参数文件解析失败——JSONL 每行一个 JSON 对象')
    }
  }

  async function handleSubmit() {
    const values = await form.validateFields()
    if (shards.length === 0) {
      message.error('还没有参数组')
      return
    }
    try {
      const created = await createBatch.mutateAsync({
        project_id: projectId as string,
        template_version_id: templateVersionId as string,
        name: values.name,
        param_set: shards.map((shard) => ({
          index: shard.index,
          parameters: shard.parameters,
          // **每个分片都要带资源规格**——空规格的分片排不进队列，
          // 只会一直停在「等待重试」
          resource_request: {
            cpu_cores: resources.cpu_cores,
            mem_mb: resources.mem_mb,
            gpu_count: resources.gpu_count,
            max_runtime_seconds: resources.max_runtime_seconds,
          },
        })),
        max_concurrency: values.max_concurrency ?? 10,
        priority: values.priority ?? 100,
        inputs: Object.entries(inputs).map(([role, file]) => ({
          role,
          artifact_id: file.artifactId,
          filename: file.filename,
        })),
      } as Schemas['BatchCreateRequest'])
      message.success('批次已创建')
      navigate(`/batches/${created.id}`)
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  const previewColumns: ColumnsType<ShardPreview> = [
    { title: '序号', dataIndex: 'index', key: 'index', width: 80 },
    ...dimensions
      .filter((item) => item.key)
      .map((item) => ({
        title: item.key,
        dataIndex: 'parameters',
        key: item.key,
        render: (_value: unknown, record: ShardPreview) => record.parameters[item.key] ?? '—',
      })),
  ]

  return (
    <>
      <PageHeader title="新建批次" description="同一套模板跑多组参数；每个分片都是一个普通作业。" />
      <Card>
        <Row gutter={16}>
          <Col span={12}>
            <Typography.Text strong>项目</Typography.Text>
            <Select
              showSearch
              placeholder="选择项目"
              style={{ width: '100%', marginTop: 8 }}
              value={projectId ?? undefined}
              onChange={setProjectId}
              options={(projects.data?.items ?? []).map((project) => ({
                value: project.id,
                label: project.name,
              }))}
            />
          </Col>
          <Col span={12}>
            <Typography.Text strong>模板</Typography.Text>
            <Select
              showSearch
              placeholder="选择模板"
              style={{ width: '100%', marginTop: 8 }}
              value={templateVersionId ?? undefined}
              onChange={setTemplateVersionId}
              options={(templates.data ?? []).map((item) => ({
                value: item.id,
                label: `${item.name} v${item.version}`,
              }))}
            />
          </Col>
        </Row>

        <Typography.Text strong style={{ display: 'block', marginTop: 24 }}>
          参数来源
        </Typography.Text>
        <Radio.Group
          value={mode}
          onChange={(event) => setMode(event.target.value as 'grid' | 'file')}
          style={{ marginTop: 8 }}
        >
          <Radio value="grid">参数网格</Radio>
          <Radio value="file">上传参数文件</Radio>
        </Radio.Group>

        {mode === 'grid' ? (
          <div style={{ marginTop: 12 }}>
            {dimensions.map((dimension, index) => {
              const schema = dimension.key ? properties[dimension.key] : undefined
              const declared = Boolean(dimension.key && schema)
              return (
                <div className="batch-dimension" key={index}>
                  <Space size={8} wrap>
                    <AutoComplete
                      options={parameterOptions}
                      placeholder="参数名，例如 encut"
                      style={{ width: 240 }}
                      value={dimension.key}
                      onChange={(value) => {
                        const next = [...dimensions]
                        next[index] = { ...dimension, key: value }
                        setDimensions(next)
                      }}
                    />
                    <Select
                      mode="tags"
                      placeholder="取值（回车添加）"
                      style={{ minWidth: 320 }}
                      value={dimension.values}
                      onChange={(values: string[]) => {
                        const next = [...dimensions]
                        next[index] = { ...dimension, values }
                        setDimensions(next)
                      }}
                    />
                    <Button
                      type="text"
                      danger
                      icon={<DeleteOutlined />}
                      disabled={dimensions.length === 1}
                      onClick={() => setDimensions(dimensions.filter((_, i) => i !== index))}
                    />
                  </Space>
                  {dimension.key ? (
                    <div className="batch-dimension__hint">
                      {declared ? (
                        schema?.title ?? dimension.key
                      ) : (
                        // **模板没声明这个参数**——提交时会被模板的校验挡下，
                        // 提前说清楚比提交完报错强
                        <Typography.Text type="warning" style={{ fontSize: 12 }}>
                          模板没有声明参数「{dimension.key}」，提交时会被校验挡下
                        </Typography.Text>
                      )}
                      {schema?.description ? ` · ${schema.description}` : ''}
                    </div>
                  ) : null}
                </div>
              )
            })}
            <Button
              icon={<PlusOutlined />}
              onClick={() => setDimensions([...dimensions, { key: '', values: [] }])}
            >
              增加一个维度
            </Button>
          </div>
        ) : (
          <div style={{ marginTop: 12 }}>
            <Upload.Dragger
              accept=".csv,.jsonl,.txt"
              beforeUpload={(file) => {
                void handleFileUpload(file)
                return false
              }}
              showUploadList={false}
              maxCount={1}
            >
              <p className="ant-upload-drag-icon">
                <UploadOutlined />
              </p>
              <p className="ant-upload-text">上传 CSV 或 JSONL 参数文件</p>
              <p className="ant-upload-hint">
                CSV 第一行是参数名；JSONL 每行一个 JSON 对象
              </p>
            </Upload.Dragger>
          </div>
        )}

        <Typography.Text strong style={{ display: 'block', marginTop: 24 }}>
          每个分片的资源规格
        </Typography.Text>
        <div style={{ marginTop: 8 }}>
          <ResourceSlider value={resources} onChange={setResources} />
        </div>

        <Typography.Text strong style={{ display: 'block', marginTop: 24 }}>
          输入文件（全部分片共用）
        </Typography.Text>
        <div style={{ marginTop: 8 }}>
          {projectId ? (
            <FileUploader
              projectId={projectId}
              value={inputs}
              onChange={setInputs}
              requiredRoles={requiredInputs}
            />
          ) : (
            <Typography.Text type="secondary">先选项目</Typography.Text>
          )}
        </div>

        <Form
          form={form}
          layout="inline"
          style={{ marginTop: 24, display: 'flex', gap: 16, flexWrap: 'wrap' }}
        >
          <Form.Item name="name" label="批次名" rules={[{ required: true, message: '请输入批次名' }]}>
            <Input placeholder="例如：encut 扫描" style={{ width: 220 }} />
          </Form.Item>
          <Form.Item name="max_concurrency" label="并发上限" initialValue={10}>
            <InputNumber min={1} max={200} style={{ width: 120 }} />
          </Form.Item>
          <Form.Item name="priority" label="优先级" initialValue={100}>
            <InputNumber min={0} max={1000} style={{ width: 120 }} />
          </Form.Item>
        </Form>

        <Typography.Text strong style={{ display: 'block', marginTop: 16 }}>
          预览（共 {shards.length} 个分片）
        </Typography.Text>
        <Table
          size="small"
          style={{ marginTop: 8 }}
          rowKey="index"
          columns={previewColumns}
          dataSource={mode === 'grid' ? shards.slice(0, 20) : fileShards.slice(0, 20)}
          pagination={false}
        />
        {shards.length > 20 ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            只预览前 20 行，提交时会带上全部 {shards.length} 个分片。
          </Typography.Text>
        ) : null}

        <div style={{ marginTop: 24, textAlign: 'right' }}>
          <Space>
            <Button onClick={() => navigate('/batches')}>取消</Button>
            <Button
              type="primary"
              loading={createBatch.isPending}
              disabled={!projectId || !templateVersionId || shards.length === 0}
              onClick={() => void handleSubmit()}
            >
              创建批次
            </Button>
          </Space>
        </div>
      </Card>
    </>
  )
}
