/**
 * 软件目录。
 *
 * **用卡片，不用表格**——软件目录是"挑一个软件来跑"，
 * 表格那几列（版本数、模板数）不如一张卡上的标签直观。
 *
 * **按物理分类分组**——平台服务的是科学计算，
 * 用户先想的是"我要做电子结构还是分子动力学"，不是"我要找哪个软件"。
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
import { Button, Card, Input, Select, Space, Tag, Tooltip, Typography } from 'antd'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { fetchApplicationVersions, useApplications, useTemplates } from '@/api/catalog'
import { queryKeys } from '@/api/common'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { categoryStyle, compareCategory, licenseTypeLabel } from './catalogMeta'

/** 授权状态的展示色——不能只靠颜色区分，所以每处都带文字。 */
function licenseTag(licensed: boolean) {
  return licensed ? <Tag color="success">已授权</Tag> : <Tag color="warning">未授权</Tag>
}

export function CatalogPage() {
  const navigate = useNavigate()
  const applications = useApplications()
  const [keyword, setKeyword] = useState('')
  const [category, setCategory] = useState<string | undefined>()
  const [licensedOnly, setLicensedOnly] = useState<string | undefined>()

  const all = useMemo(() => applications.data ?? [], [applications.data])

  const categories = useMemo(() => {
    const set = new Set(all.map((item) => item.category))
    return [...set]
      .sort(compareCategory)
      .map((value) => ({ value, label: value }))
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

  /** 每个软件的模板——卡上要列出"能拿它做什么"。 */
  const templatesByApp = useMemo(() => {
    const map = new Map<string, typeof templates>()
    for (const template of templates) {
      const owner = versionOwner.get(template.application_version_id)
      if (!owner) {
        continue
      }
      const list = map.get(owner) ?? []
      list.push(template)
      map.set(owner, list)
    }
    return map
  }, [templates, versionOwner])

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
    return [...map.entries()].sort((a, b) => compareCategory(a[0], b[0]))
  }, [filtered])

  return (
    <Page
      title="软件管理"
      description="平台已纳管的仿真软件与版本；未授权的商业软件会标注出来。"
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
      <div className="job-stats">
        <StatCard title="软件" value={stats.total} suffix="个" hint="目录里的全部软件" />
        <StatCard
          title="已授权"
          value={stats.licensed}
          suffix="个"
          valueStyle={stats.licensed > 0 ? { color: 'var(--success)' } : undefined}
        />
        <StatCard
          title="未授权"
          value={stats.unlicensed}
          suffix="个"
          valueStyle={stats.unlicensed > 0 ? { color: 'var(--warning)' } : undefined}
        />
        <StatCard
          title="可见版本 / 模板"
          value={`${stats.versionTotal} / ${stats.templateTotal}`}
          hint="当前筛选范围内"
        />
      </div>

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
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {grouped.map(([groupName, items]) => (
            <div key={groupName}>
              <div className="sw-section">
                <span className="sw-section__name">{groupName}</span>
                <span className="sw-section__count">{items.length} 个软件</span>
              </div>
              <div className="sw-grid">
                {items.map((application) => {
                  const appTemplates = templatesByApp.get(application.id) ?? []
                  const usable = appTemplates.find((template) => template.is_active)
                  const style = categoryStyle(application.category)
                  return (
                    <div key={application.id} className="sw-card">
                      <div className="sw-card__cover" style={{ background: style.color }}>
                        <span className="sw-card__icon">{style.icon}</span>
                        <span className="sw-card__license">{licenseTag(application.licensed)}</span>
                      </div>
                      <div className="sw-card__body">
                        <div
                          className="sw-card__name"
                          role="button"
                          tabIndex={0}
                          onClick={() => navigate(`/catalog/applications/${application.id}`)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter') {
                              navigate(`/catalog/applications/${application.id}`)
                            }
                          }}
                        >
                          {application.name}
                        </div>
                        <div className="sw-card__vendor">
                          {application.vendor ?? '—'} · {licenseTypeLabel(application.license_type)}
                        </div>
                        {application.license_note ? (
                          <div className="sw-card__note">{application.license_note}</div>
                        ) : null}
                        <div className="sw-card__templates">
                          {appTemplates.length === 0 ? (
                            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                              还没有发布模板
                            </Typography.Text>
                          ) : (
                            appTemplates
                              .slice(0, 3)
                              .map((template) => (
                                <Tag key={template.id} color={template.is_active ? undefined : 'default'}>
                                  {template.name}
                                </Tag>
                              ))
                          )}
                          {appTemplates.length > 3 ? (
                            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                              +{appTemplates.length - 3}
                            </Typography.Text>
                          ) : null}
                        </div>
                        <div className="sw-card__footer">
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {counts.versions.get(application.id) ?? 0} 个版本 ·{' '}
                            {counts.templateCount.get(application.id) ?? 0} 个模板
                          </Typography.Text>
                        </div>
                        {/*
                         **按钮占满整行**——卡片的主要动作只有一个
                         （拿这个软件去跑作业），挤在角落里会看不见。
                         不可用时也要留着并说明原因，不能悄悄消失。
                         */}
                        <Tooltip
                          title={
                            !application.licensed
                              ? `当前租户还没有 ${application.name} 的许可`
                              : !usable
                                ? '这个软件还没有可用的模板'
                                : undefined
                          }
                        >
                          <Button
                            block
                            className="sw-card__action"
                            type="primary"
                            disabled={!usable || !application.licensed}
                            onClick={() =>
                              usable && navigate(`/jobs/new?templateVersionId=${usable.id}`)
                            }
                          >
                            新建作业
                          </Button>
                        </Tooltip>
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          ))}
        </Space>
      )}
    </Page>
  )
}
