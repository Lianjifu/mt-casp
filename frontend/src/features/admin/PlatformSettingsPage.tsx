/** 平台设置：把管理入口收在一页。 */

import { Card, Space, Typography } from 'antd'
import { useNavigate } from 'react-router-dom'

import { PageHeader } from '@/components/common/PageHeader'

const ENTRIES = [
  { path: '/admin/tenants', title: '租户管理', description: '开户、改状态、授予数据访问权' },
  { path: '/admin/clusters', title: '集群与资源池', description: '接入集群、维护资源池与令牌' },
  { path: '/admin/quotas', title: '配额', description: '六个维度的上限与周期窗口' },
  { path: '/admin/price-books', title: '单价簿', description: '成本估算的单价来源' },
  { path: '/admin/templates', title: '模板', description: '参数 Schema 与资源策略的发布入口' },
  { path: '/admin/audit', title: '审计日志', description: '变更留痕与越权记录' },
]

export function PlatformSettingsPage() {
  const navigate = useNavigate()
  return (
    <Card>
      <PageHeader title="平台设置" description="平台级配置的入口集合。" />
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        {ENTRIES.map((entry) => (
          <Card
            key={entry.path}
            size="small"
            hoverable
            onClick={() => navigate(entry.path)}
            title={entry.title}
          >
            <Typography.Text type="secondary">{entry.description}</Typography.Text>
          </Card>
        ))}
      </Space>
    </Card>
  )
}
