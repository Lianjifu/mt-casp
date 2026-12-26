/**
 * 模板发布。
 *
 * **参数 Schema 用表单编辑**——直接写 JSON 容易漏引号，
 * 表单化能提前发现结构错误。
 */

import { App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Table } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import { publishTemplate } from '@/api/admin'
import { useApplicationVersions, useApplications } from '@/api/catalog'
import { PageHeader } from '@/components/common/PageHeader'

interface PublishForm {
  application_version_id: string
  name: string
  parameters: string
  required_inputs: string
  cpu_min: number
  cpu_max: number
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

  const columns: ColumnsType<{ id: string; name: string; version: number; tenant_id: string | null }> = [
    { title: '模板', dataIndex: 'name', key: 'name' },
    { title: '版本', dataIndex: 'version', key: 'version', width: 90 },
    {
      title: '租户',
      dataIndex: 'tenant_id',
      key: 'tenant_id',
      width: 140,
      render: (value: string | null) => (value ? value.slice(0, 8) : '平台级'),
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

  return (
    <Card>
      <PageHeader
        title="模板管理"
        description="模板是审批过的执行契约：参数 Schema、资源上下限与必需输入都在这里声明。"
        extra={
          <Button type="primary" onClick={() => setOpen(true)}>
            发布模板
          </Button>
        }
      />
      <Space direction="vertical" style={{ width: '100%' }}>
        <Table
          rowKey="id"
          columns={columns}
          dataSource={[]}
          pagination={false}
          locale={{ emptyText: '后端暂未提供模板列表接口，请到软件目录查看已发布模板' }}
        />
      </Space>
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
    </Card>
  )
}
