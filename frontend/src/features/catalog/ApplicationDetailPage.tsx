/** 软件详情：版本、可用模板与「用此模板新建任务」。 */

import { Table, Card, Descriptions, Empty, Space, Tag, Typography, Button } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useParams, useNavigate } from 'react-router-dom'

import { useApplicationVersions, useApplications, useTemplates } from '@/api/catalog'
import { PageHeader } from '@/components/common/PageHeader'

export function ApplicationDetailPage() {
  const { applicationId = '' } = useParams()
  const navigate = useNavigate()
  const applications = useApplications()
  const versions = useApplicationVersions(applicationId)
  const templates = useTemplates(applicationId)

  const application = (applications.data ?? []).find((item) => item.id === applicationId)

  const versionColumns: ColumnsType<NonNullable<typeof versions.data>[number]> = [
    { title: '版本', dataIndex: 'version', key: 'version', width: 120 },
    { title: '模块', dataIndex: 'module_name', key: 'module_name' },
    { title: '可执行文件', dataIndex: 'binary_path', key: 'binary_path' },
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
  ]

  return (
    <>
      <PageHeader
        title={application?.name ?? '软件详情'}
        description={
          application
            ? `${application.category}${application.vendor ? ` · ${application.vendor}` : ''}`
            : '加载中…'
        }
        extra={
          application && !application.licensed ? <Tag color="orange">当前租户未授权</Tag> : null
        }
      />
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Card title="版本" size="small">
          <Table
            size="small"
            rowKey="id"
            loading={versions.isLoading}
            columns={versionColumns}
            dataSource={versions.data ?? []}
            pagination={false}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无版本" /> }}
          />
        </Card>
        <Card title="可用模板" size="small">
          {(templates.data ?? []).length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该软件还没有发布模板" />
          ) : (
            <Space direction="vertical" style={{ width: '100%' }}>
              {(templates.data ?? []).map((template) => (
                <div
                  key={template.id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '8px 0',
                    borderBottom: '1px solid #f0f0f0',
                  }}
                >
                  <Space>
                    <Typography.Text strong>{template.name}</Typography.Text>
                    <Tag>v{template.version}</Tag>
                    {template.is_active ? null : <Tag color="default">已停用</Tag>}
                  </Space>
                  <Button
                    type="primary"
                    size="small"
                    disabled={!template.is_active || (application ? !application.licensed : true)}
                    onClick={() => navigate(`/jobs/new?templateVersionId=${template.id}`)}
                  >
                    用此模板新建任务
                  </Button>
                </div>
              ))}
            </Space>
          )}
        </Card>
        <Card size="small" title="说明">
          <Descriptions size="small" column={1}>
            <Descriptions.Item label="许可类型">
              {application?.license_type ?? '—'}
            </Descriptions.Item>
            <Descriptions.Item label="许可说明">
              {application?.license_note ?? '—'}
            </Descriptions.Item>
          </Descriptions>
        </Card>
      </Space>
    </>
  )
}
