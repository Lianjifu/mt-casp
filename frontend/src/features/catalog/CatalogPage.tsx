/**
 * 软件目录。
 *
 * **未授权的软件显式标注**——商业软件没授权时不能让用户以为可以提交，
 * 也不能只靠颜色区分。
 *
 * **版本数与模板数是查出来的，不是估的**——版本列表按软件逐个拉，
 * 模板列表一次拉全量再按软件版本归属统计；没有这两个接口就没法显示，
 * 所以不显示比显示假数字强。
 */

import { SearchOutlined } from '@ant-design/icons'
import { useQueries } from '@tanstack/react-query'
import {
  Button,
  Card,
  Col,
  Input,
  Row,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import {
  fetchApplicationVersions,
  useApplications,
  useTemplates,
} from '@/api/catalog'
import { queryKeys } from '@/api/common'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

type ViewMode = 'grid' | 'table'

/** 授权状态的展示色——不能只靠颜色区分，所以每处都带文字。 */
function licenseTag(licensed: boolean) {
  return licensed ? <Tag color="green">已授权</Tag> : <Tag color="orange">未授权</Tag>
}

export function CatalogPage() {
  const navigate = useNavigate()
  const applications = useApplications()
  const [keyword, setKeyword] = useState('')
  const [category, setCategory] = useState<string | undefined>()
  const [licensedOnly, setLicensedOnly] = useState<string | undefined>()
  const [view, setView] = useState<ViewMode>('grid')

  const all = useMemo(() => applications.data ?? [], [applications.data])

  const categories = useMemo(() => {
    const set = new Set(all.map((item) => item.category))
    return [...set].map((value) => ({ value, label: value }))
  }, [all])

  /** 先按分类与授权状态筛，再按关键字筛——分类是后端字段，先筛能少查。 */
  const filtered = useMemo(() => {
    const needle = keyword.trim().toLowerCase()
    return all.filter((item) => {
      if (category && item.category !== category) {
        return false
      }
      if (licensedOnly === 'licensed' && !item.licensed) {
        return false
      }
      if (licensedOnly === 'unlicensed' && item.licensed) {
        return false
      }
      if (!needle) {
        return true
      }
      return (
        item.name.toLowerCase().includes(needle) ||
        item.slug.toLowerCase().includes(needle) ||
        (item.vendor ?? '').toLowerCase().includes(needle)
      )
    })
  }, [all, keyword, category, licensedOnly])

  /**
   * 版本数——每个软件一个请求。
   * 只对**当前可见的**软件发请求，避免翻到第 50 个软件时打 50 个请求。
   */
  const versionQueries = useQueries({
    queries: filtered.map((application) => ({
      queryKey: queryKeys.applicationVersions(application.id),
      queryFn: () => fetchApplicationVersions(application.id),
      staleTime: 60_000,
    })),
  })

  /** 模板一次拉全量，再按"应用版本 → 软件"归属统计。 */
  const templateQuery = useTemplates()

  const templates = useMemo(() => templateQuery.data ?? [], [templateQuery.data])

  /** 软件版本 ID → 所属软件 ID。模板只带应用版本 ID，要靠它反查。 */
  const versionOwner = useMemo(() => {
    const map = new Map<string, string>()
    filtered.forEach((application, index) => {
      for (const version of versionQueries[index]?.data ?? []) {
        map.set(version.id, application.id)
      }
    })
    return map
  }, [filtered, versionQueries])

  const counts = useMemo(() => {
    const versions = new Map<string, number>()
    const templateCount = new Map<string, number>()
    filtered.forEach((application, index) => {
      versions.set(application.id, (versionQueries[index]?.data ?? []).length)
    })
    for (const template of templates) {
      const owner = versionOwner.get(template.application_version_id)
      if (owner) {
        templateCount.set(owner, (templateCount.get(owner) ?? 0) + 1)
      }
    }
    return { versions, templateCount }
  }, [filtered, versionQueries, templates, versionOwner])

  const stats = useMemo(() => {
    const licensed = all.filter((item) => item.licensed).length
    const versionTotal = filtered.reduce((sum, item) => sum + (counts.versions.get(item.id) ?? 0), 0)
    const templateTotal = filtered.reduce(
      (sum, item) => sum + (counts.templateCount.get(item.id) ?? 0),
      0,
    )
    return {
      total: all.length,
      licensed,
      unlicensed: all.length - licensed,
      versionTotal,
      templateTotal,
    }
  }, [all, filtered, counts])

  const hasFilter = Boolean(keyword.trim()) || Boolean(category) || Boolean(licensedOnly)

  function clearFilters() {
    setKeyword('')
    setCategory(undefined)
    setLicensedOnly(undefined)
  }

  const grouped = useMemo(() => {
    const map = new Map<string, typeof filtered>()
    for (const item of filtered) {
      const list = map.get(item.category) ?? []
      list.push(item)
      map.set(item.category, list)
    }
    return [...map.entries()]
  }, [filtered])

  const columns: ColumnsType<(typeof filtered)[number]> = [
    {
      title: '软件',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <a onClick={() => navigate(`/catalog/applications/${record.id}`)}>{value}</a>
      ),
    },
    {
      title: '标识',
      dataIndex: 'slug',
      key: 'slug',
      width: 160,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '分类',
      dataIndex: 'category',
      key: 'category',
      width: 140,
    },
    {
      title: '厂商',
      dataIndex: 'vendor',
      key: 'vendor',
      width: 140,
      render: (value: string | null) => value ?? '—',
    },
    {
      title: '版本数',
      key: 'versions',
      width: 90,
      align: 'right',
      render: (_, record) => <span className="tabular">{counts.versions.get(record.id) ?? 0}</span>,
    },
    {
      title: '模板数',
      key: 'templates',
      width: 90,
      align: 'right',
      render: (_, record) => (
        <span className="tabular">{counts.templateCount.get(record.id) ?? 0}</span>
      ),
    },
    {
      title: '授权',
      key: 'license',
      width: 100,
      render: (_, record) => licenseTag(record.licensed),
    },
  ]

  return (
    <Page
      title="软件管理"
      description="平台已纳管的软件与版本；未授权的商业软件会标注出来。"
      actions={
        <Segmented
          value={view}
          onChange={(value) => setView(value as ViewMode)}
          options={[
            { value: 'grid', label: '卡片' },
            { value: 'table', label: '表格' },
          ]}
        />
      }
      filters={
        <>
          <Input
            prefix={<SearchOutlined />}
            placeholder="搜索软件名称、标识或厂商"
            allowClear
            style={{ width: 240 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <Select
            allowClear
            placeholder="全部分类"
            style={{ minWidth: 150 }}
            value={category}
            onChange={setCategory}
            options={categories}
          />
          <Select
            allowClear
            placeholder="全部授权状态"
            style={{ minWidth: 150 }}
            value={licensedOnly}
            onChange={setLicensedOnly}
            options={[
              { value: 'licensed', label: '已授权' },
              { value: 'unlicensed', label: '未授权' },
            ]}
          />
          {hasFilter ? (
            <Button onClick={clearFilters} type="link">
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard title="软件" value={stats.total} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="已授权" value={stats.licensed} suffix="个" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="未授权"
            value={stats.unlicensed}
            suffix="个"
            valueStyle={
              stats.unlicensed > 0 ? { color: 'var(--warning)' } : undefined
            }
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="可见版本 / 模板"
            value={`${stats.versionTotal} / ${stats.templateTotal}`}
            hint="当前筛选范围内"
          />
        </Col>
      </Row>

      {applications.isLoading ? (
        <Card loading />
      ) : filtered.length === 0 ? (
        <Card>
          <EmptyState
            filtered={hasFilter}
            onClearFilters={clearFilters}
            description={hasFilter ? undefined : '软件目录是空的'}
          />
        </Card>
      ) : view === 'table' ? (
        <Card size="small" className="app-card">
          <Table
            rowKey="id"
            size="small"
            loading={applications.isLoading}
            columns={columns}
            dataSource={filtered}
            pagination={false}
          />
        </Card>
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {grouped.map(([groupName, items]) => (
            <div key={groupName}>
              <div className="section-label" style={{ marginBottom: 8 }}>
                {groupName}
              </div>
              <Row gutter={[16, 16]}>
                {items.map((application) => (
                  <Col key={application.id} xs={24} sm={12} lg={8} xl={6}>
                    <Card
                      size="small"
                      hoverable
                      className="app-card"
                      onClick={() => navigate(`/catalog/applications/${application.id}`)}
                      style={{ opacity: application.licensed ? 1 : 0.85 }}
                    >
                      <Space direction="vertical" size={4} style={{ width: '100%' }}>
                        <Space size={6} wrap>
                          <Typography.Text strong>{application.name}</Typography.Text>
                          {licenseTag(application.licensed)}
                        </Space>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {application.vendor ?? '—'} · {application.license_type}
                        </Typography.Text>
                        {application.license_note ? (
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {application.license_note}
                          </Typography.Text>
                        ) : null}
                        <Space size={6}>
                          <Tag>{counts.versions.get(application.id) ?? 0} 个版本</Tag>
                          <Tag>{counts.templateCount.get(application.id) ?? 0} 个模板</Tag>
                        </Space>
                      </Space>
                    </Card>
                  </Col>
                ))}
              </Row>
            </div>
          ))}
        </Space>
      )}
    </Page>
  )
}
