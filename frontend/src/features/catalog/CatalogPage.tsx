/**
 * 软件目录。
 *
 * **未授权的软件显式标注**——商业软件没授权时不能让用户以为可以提交，
 * 也不能只靠颜色区分。
 */

import { SearchOutlined } from '@ant-design/icons'
import { Card, Col, Input, Row, Space, Tag, Typography } from 'antd'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { useApplications } from '@/api/catalog'
import { EmptyState } from '@/components/common/EmptyState'
import { PageHeader } from '@/components/common/PageHeader'

export function CatalogPage() {
  const navigate = useNavigate()
  const applications = useApplications()
  const [keyword, setKeyword] = useState('')

  const grouped = useMemo(() => {
    const items = applications.data ?? []
    const filtered = items.filter((item) =>
      keyword ? item.name.toLowerCase().includes(keyword.toLowerCase()) : true,
    )
    const map = new Map<string, typeof filtered>()
    for (const item of filtered) {
      const list = map.get(item.category) ?? []
      list.push(item)
      map.set(item.category, list)
    }
    return [...map.entries()]
  }, [applications.data, keyword])

  return (
    <div>
      <PageHeader
        title="软件目录"
        description="平台已纳管的软件与版本；未授权的商业软件会标注出来。"
        extra={
          <Input
            prefix={<SearchOutlined />}
            placeholder="搜索软件"
            allowClear
            style={{ width: 240 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        }
      />
      {applications.isLoading ? (
        <Card loading />
      ) : grouped.length === 0 ? (
        <Card>
          <EmptyState filtered={Boolean(keyword)} onClearFilters={() => setKeyword('')} />
        </Card>
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {grouped.map(([category, items]) => (
            <div key={category}>
              <Typography.Title level={5} style={{ marginBottom: 8 }}>
                {category}
              </Typography.Title>
              <Row gutter={[16, 16]}>
                {items.map((application) => (
                  <Col key={application.id} xs={24} sm={12} lg={8} xl={6}>
                    <Card
                      size="small"
                      hoverable
                      onClick={() => navigate(`/catalog/applications/${application.id}`)}
                      style={{ opacity: application.licensed ? 1 : 0.6 }}
                    >
                      <Space direction="vertical" size={4}>
                        <Space>
                          <Typography.Text strong>{application.name}</Typography.Text>
                          {application.licensed ? null : <Tag color="orange">未授权</Tag>}
                        </Space>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {application.vendor ?? '—'} · {application.license_type}
                        </Typography.Text>
                        {application.license_note ? (
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {application.license_note}
                          </Typography.Text>
                        ) : null}
                      </Space>
                    </Card>
                  </Col>
                ))}
              </Row>
            </div>
          ))}
        </Space>
      )}
    </div>
  )
}
