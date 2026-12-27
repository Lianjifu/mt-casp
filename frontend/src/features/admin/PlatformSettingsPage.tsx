/**
 * 平台设置。
 *
 * **这一页是入口索引，不是配置页**——真正的配置在各自页面里改。
 * 所以它的价值在于"现在平台长什么样"：几个关键数字摆出来，
 * 管理员不用先点进四个页面才知道集群和租户的情况。
 */

import {
  AuditOutlined,
  ClusterOutlined,
  DatabaseOutlined,
  DollarOutlined,
  FileTextOutlined,
  SettingOutlined,
  TeamOutlined,
} from '@ant-design/icons'
import { Card, Col, Row, Space, Tag, Typography } from 'antd'
import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'

import { useClusters, usePriceBooks, useTenants } from '@/api/admin'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

interface Entry {
  path: string
  title: string
  description: string
  icon: React.ReactNode
  /** 归属的分区——设置项按职责分堆，比一长条好找。 */
  group: string
}

/** 入口按职责分三组：谁在用、跑在哪、算多少钱。 */
const ENTRIES: Entry[] = [
  {
    path: '/admin/tenants',
    title: '租户管理',
    description: '开户、改状态、授予数据访问权',
    icon: <TeamOutlined />,
    group: '租户与权限',
  },
  {
    path: '/admin/clusters',
    title: '集群与资源池',
    description: '接入集群、维护资源池与令牌',
    icon: <ClusterOutlined />,
    group: '租户与权限',
  },
  {
    path: '/admin/quotas',
    title: '配额',
    description: '六个维度的上限与周期窗口',
    icon: <DatabaseOutlined />,
    group: '租户与权限',
  },
  {
    path: '/admin/templates',
    title: '模板',
    description: '参数 Schema 与资源策略的发布入口',
    icon: <FileTextOutlined />,
    group: '算力与成本',
  },
  {
    path: '/admin/price-books',
    title: '单价簿',
    description: '成本估算的单价来源',
    icon: <DollarOutlined />,
    group: '算力与成本',
  },
  {
    path: '/admin/audit',
    title: '审计日志',
    description: '变更留痕与越权记录',
    icon: <AuditOutlined />,
    group: '可观测',
  },
]

const GROUP_ORDER = ['租户与权限', '算力与成本', '可观测']

export function PlatformSettingsPage() {
  const navigate = useNavigate()
  const tenants = useTenants()
  const clusters = useClusters()
  const books = usePriceBooks()

  const tenantItems = useMemo(() => tenants.data ?? [], [tenants.data])
  const clusterItems = useMemo(() => clusters.data ?? [], [clusters.data])
  const bookItems = useMemo(() => books.data ?? [], [books.data])

  const stats = useMemo(() => {
    const activeTenants = tenantItems.filter((tenant) => tenant.status === 'ACTIVE').length
    const healthyClusters = clusterItems.filter((cluster) => cluster.status === 'HEALTHY').length
    const activeBooks = bookItems.filter((book) => book.status === 'ACTIVE').length
    return { activeTenants, healthyClusters, activeBooks }
  }, [tenantItems, clusterItems, bookItems])

  return (
    <Page
      title="平台设置"
      description="平台级配置的入口集合；这里也能一眼看到平台当前的规模。"
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard
            title="租户"
            value={tenantItems.length}
            suffix="个"
            hint={`${stats.activeTenants} 个启用中`}
            onClick={() => navigate('/admin/tenants')}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="集群"
            value={clusterItems.length}
            suffix="个"
            hint={`${stats.healthyClusters} 个健康`}
            onClick={() => navigate('/admin/clusters')}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="价簿"
            value={bookItems.length}
            suffix="个"
            hint={`${stats.activeBooks} 个已激活`}
            onClick={() => navigate('/admin/price-books')}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="设置入口"
            value={ENTRIES.length}
            suffix="项"
            icon={<SettingOutlined style={{ color: 'var(--text-tertiary)' }} />}
          />
        </Col>
      </Row>

      {GROUP_ORDER.map((group) => {
        const entries = ENTRIES.filter((entry) => entry.group === group)
        if (entries.length === 0) {
          return null
        }
        return (
          <div key={group} style={{ marginBottom: 24 }}>
            <div className="section-label" style={{ marginBottom: 12 }}>
              {group}
            </div>
            <Row gutter={[16, 16]}>
              {entries.map((entry) => (
                <Col key={entry.path} xs={24} md={12} lg={8}>
                  <Card
                    className="app-card"
                    hoverable
                    onClick={() => navigate(entry.path)}
                    styles={{ body: { padding: 20 } }}
                  >
                    <Space direction="vertical" size={8} style={{ width: '100%' }}>
                      <Space size={10}>
                        <span style={{ color: 'var(--brand-500)', fontSize: 18 }}>{entry.icon}</span>
                        <Typography.Text strong style={{ fontSize: 15 }}>
                          {entry.title}
                        </Typography.Text>
                      </Space>
                      <Typography.Text type="secondary" style={{ fontSize: 13 }}>
                        {entry.description}
                      </Typography.Text>
                      <Tag color="blue" style={{ width: 'fit-content' }}>
                        进入
                      </Tag>
                    </Space>
                  </Card>
                </Col>
              ))}
            </Row>
          </div>
        )
      })}
    </Page>
  )
}
