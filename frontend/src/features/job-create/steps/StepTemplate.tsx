/**
 * Step2：选择软件与模板。
 *
 * **未授权的商业软件要禁用并说明原因**——用户看不到为什么不能选，
 * 就会以为是系统坏了。
 */

import { Alert, Card, Col, Empty, List, Row, Space, Tag, Typography } from 'antd'
import { useState } from 'react'

import { useApplications, useTemplates } from '@/api/catalog'
import { parseTemplateSpec } from '@/api/templateSpec'
import { licenseTypeLabel } from '@/features/catalog/catalogMeta'

interface StepTemplateProps {
  value: string | null
  onChange: (templateVersionId: string | null) => void
}

export function StepTemplate({ value, onChange }: StepTemplateProps) {
  const applications = useApplications()
  const [applicationId, setApplicationId] = useState<string | undefined>()
  const templates = useTemplates(applicationId)

  const items = applications.data ?? []
  const templateItems = templates.data ?? []
  const current = templateItems.find((item) => item.id === value)

  return (
    <Row gutter={16}>
      <Col span={8}>
        <Card size="small" title="软件">
          {items.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无软件" />
          ) : (
            <List
              size="small"
              dataSource={items}
              renderItem={(application) => {
                const disabled = !application.licensed
                return (
                  <List.Item
                    style={{
                      cursor: disabled ? 'not-allowed' : 'pointer',
                      opacity: disabled ? 0.55 : 1,
                    }}
                    onClick={() => {
                      if (!disabled) {
                        setApplicationId(application.id)
                      }
                    }}
                  >
                    <List.Item.Meta
                      title={
                        <Space>
                          {application.name}
                          {disabled ? <Tag color="orange">未授权</Tag> : null}
                        </Space>
                      }
                      description={
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {application.category} · {licenseTypeLabel(application.license_type)}
                        </Typography.Text>
                      }
                    />
                  </List.Item>
                )
              }}
            />
          )}
        </Card>
      </Col>
      <Col span={16}>
        <Card size="small" title="模板">
          {!applicationId ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="先在左侧选择一个软件"
            />
          ) : templateItems.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该软件还没有发布模板" />
          ) : (
            <Space direction="vertical" style={{ width: '100%' }}>
              {templateItems.map((template) => {
                const spec = parseTemplateSpec(template.spec)
                const params = Object.entries(spec.schema.properties ?? {}).map(
                  ([key, prop]) => prop.title ?? key,
                )
                const requiredInputs = spec.requiredInputs
                return (
                  <Card
                    key={template.id}
                    size="small"
                    hoverable
                    onClick={() => onChange(template.id)}
                    style={{
                      borderColor:
                        value === template.id ? '#1668dc' : undefined,
                      background: value === template.id ? '#f0f7ff' : undefined,
                    }}
                  >
                    <Space direction="vertical" size={4}>
                      <Typography.Text strong>
                        {template.name} v{template.version}
                      </Typography.Text>
                      {params.length > 0 ? (
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          参数：{params.join('、')}
                        </Typography.Text>
                      ) : null}
                      {requiredInputs.length > 0 ? (
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          必需输入：{requiredInputs.join('、')}
                        </Typography.Text>
                      ) : null}
                    </Space>
                  </Card>
                )
              })}
            </Space>
          )}
        </Card>
      </Col>
      {current ? (
        <Col span={24}>
          <Alert
            type="success"
            showIcon
            message={`已选择模板：${current.name} v${current.version}`}
          />
        </Col>
      ) : null}
    </Row>
  )
}
