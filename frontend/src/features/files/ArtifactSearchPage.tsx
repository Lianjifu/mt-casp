/**
 * 科研数据检索。
 *
 * **结果边界由后端强制**——检索范围限定在用户可见的项目内，
 * 注入别的租户或项目的 ID 只会得到空结果。
 *
 * **结果用游标分页**——后端给的是不透明游标，
 * 客户端翻页翻不到第 51 个文件。
 */

import { DownloadOutlined, SearchOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, DatePicker, Descriptions, Drawer, Input, Row, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import type { ArtifactResponse } from '@/api/common'
import { requestDownloadUrls } from '@/api/files'
import { useProjects } from '@/api/projects'
import { useCursorPage } from '@/api/useCursorPage'
import { EmptyState } from '@/components/common/EmptyState'
import { LoadMore } from '@/components/common/LoadMore'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'
import { ARTIFACT_KIND_LABEL } from '@/constants/status'
import type { ArtifactKind } from '@/types'

const KINDS: ArtifactKind[] = ['INPUT', 'OUTPUT', 'LOG', 'CHECKPOINT', 'RESULT_SUMMARY']

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export function ArtifactSearchPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const projects = useProjects()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [kind, setKind] = useState<string | undefined>()
  // **搜索按下按钮才生效**——每敲一个字就发一次请求没有意义
  const [keyword, setKeyword] = useState('')
  const [search, setSearch] = useState('')
  const [metadata, setMetadata] = useState('')
  const [range, setRange] = useState<[string, string] | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [detail, setDetail] = useState<ArtifactResponse | null>(null)

  const query = useMemo(
    () => ({
      project_id: projectId,
      kind,
      q: search || undefined,
      metadata: metadata || undefined,
      created_after: range?.[0],
      created_before: range?.[1],
    }),
    [projectId, kind, search, metadata, range],
  )

  const artifacts = useCursorPage<ArtifactResponse>('/api/v1/artifacts', { query, limit: 50 })
  const items = artifacts.items

  const hasFilter = Boolean(projectId || kind || keyword || metadata || range)

  const stats = useMemo(() => {
    const byKind = new Map<ArtifactKind, { count: number; bytes: number }>()
    let bytes = 0
    for (const item of items) {
      bytes += item.size_bytes
      const key = item.kind as ArtifactKind
      const current = byKind.get(key) ?? { count: 0, bytes: 0 }
      current.count += 1
      current.bytes += item.size_bytes
      byKind.set(key, current)
    }
    return { bytes, byKind }
  }, [items])

  function clearFilters() {
    setProjectId(undefined)
    setKind(undefined)
    setKeyword('')
    setSearch('')
    setMetadata('')
    setRange(null)
  }

  async function handleBatchDownload() {
    if (selected.length === 0) {
      return
    }
    try {
      const result = await requestDownloadUrls(selected)
      const granted = result.items ?? []
      for (const ticket of granted) {
        window.open(ticket.url, '_blank', 'noopener')
      }
      const skipped = result.skipped ?? []
      if (skipped.length > 0) {
        message.warning(`已发起 ${granted.length} 个下载，${skipped.length} 个文件没有访问权限，已跳过`)
      } else {
        message.success(`已发起 ${granted.length} 个下载`)
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : '批量下载失败')
    }
  }

  const columns: ColumnsType<ArtifactResponse> = [
    { title: '文件名', dataIndex: 'filename', key: 'filename' },
    {
      title: '类型',
      dataIndex: 'kind',
      key: 'kind',
      width: 110,
      render: (value: string) => (
        <Tag>{ARTIFACT_KIND_LABEL[value as ArtifactKind] ?? value}</Tag>
      ),
    },
    {
      title: '大小',
      dataIndex: 'size_bytes',
      key: 'size_bytes',
      width: 120,
      align: 'right',
      render: (value: number) => (
        <span className="tabular">{formatBytes(value)}</span>
      ),
    },
    { title: '保留策略', dataIndex: 'retention_class', key: 'retention_class', width: 110 },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (value: string | null) =>
        value ? new Date(value).toLocaleString('zh-CN') : '—',
    },
    {
      title: '操作',
      key: 'actions',
      width: 150,
      render: (_, record) => (
        <Space>
          <Button type="link" size="small" onClick={() => setDetail(record)}>
            详情
          </Button>
          <Button
            type="link"
            size="small"
            icon={<DownloadOutlined />}
            onClick={async () => {
              try {
                const result = await requestDownloadUrls([record.id])
                const url = (result.items ?? [])[0]?.url
                if (url) {
                  window.open(url, '_blank', 'noopener')
                } else {
                  message.warning('没有拿到下载地址——可能没有访问权限')
                }
              } catch (error) {
                message.error(error instanceof Error ? error.message : '下载失败')
              }
            }}
          >
            下载
          </Button>
        </Space>
      ),
    },
  ]

  const metadataEntries = useMemo(
    () => Object.entries(detail?.metadata ?? {}),
    [detail],
  )

  return (
    <Page
      title="数据管理"
      description="按项目、类型、文件名与结构化元数据检索；边界由后端按可见项目强制。"
      actions={
        <Button
          type="primary"
          icon={<DownloadOutlined />}
          disabled={selected.length === 0}
          onClick={() => void handleBatchDownload()}
        >
          批量下载（{selected.length}）
        </Button>
      }
      filters={
        <>
          <Input
            prefix={<SearchOutlined />}
            placeholder="文件名模糊匹配"
            allowClear
            style={{ width: 240 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            onPressEnter={() => setSearch(keyword.trim())}
          />
          <Button size="small" onClick={() => setSearch(keyword.trim())}>
            搜索
          </Button>
          <Select
            allowClear
            placeholder="全部项目"
            style={{ minWidth: 200 }}
            value={projectId}
            onChange={setProjectId}
            options={(projects.data?.items ?? []).map((project) => ({
              value: project.id,
              label: project.name,
            }))}
          />
          <Select
            allowClear
            placeholder="全部类型"
            style={{ minWidth: 150 }}
            value={kind}
            onChange={setKind}
            options={KINDS.map((item) => ({ value: item, label: ARTIFACT_KIND_LABEL[item] }))}
          />
          <DatePicker.RangePicker
            onChange={(values) =>
              setRange(
                values?.[0] && values?.[1]
                  ? [values[0].toISOString(), values[1].toISOString()]
                  : null,
              )
            }
          />
          <Input
            placeholder='元数据过滤（JSON，如 {"system":"Fe"}）'
            allowClear
            style={{ width: 280 }}
            value={metadata}
            onChange={(event) => setMetadata(event.target.value)}
          />
          {hasFilter ? (
            <Button type="link" onClick={clearFilters}>
              清除筛选
            </Button>
          ) : null}
        </>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={8}>
          <StatCard title="已加载文件" value={items.length} suffix="个" hint="统计范围为已加载的结果" />
        </Col>
        <Col xs={12} lg={8}>
          <StatCard title="总大小" value={formatBytes(stats.bytes)} hint="已加载文件的合计体积" />
        </Col>
        <Col xs={24} lg={8}>
          <Card size="small" className="app-card" title="类型分布">
            {items.length === 0 ? (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                暂无数据
              </Typography.Text>
            ) : (
              <div className="metric-grid">
                {KINDS.map((item) => {
                  const bucket = stats.byKind.get(item)
                  return (
                    <div className="metric-tile" key={item}>
                      <div className="metric-tile__label">{ARTIFACT_KIND_LABEL[item]}</div>
                      <div className="metric-tile__value">{bucket?.count ?? 0}</div>
                      <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                        {bucket ? formatBytes(bucket.bytes) : '—'}
                      </Typography.Text>
                    </div>
                  )
                })}
              </div>
            )}
          </Card>
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          size="small"
          rowKey="id"
          loading={artifacts.loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          rowSelection={{
            selectedRowKeys: selected,
            onChange: (keys) => setSelected(keys.map((key) => String(key))),
          }}
          locale={{
            emptyText: <EmptyState filtered={hasFilter} onClearFilters={clearFilters} />,
          }}
        />
        <LoadMore
          hasMore={artifacts.hasMore}
          loading={artifacts.loadingMore}
          count={items.length}
          onLoadMore={artifacts.loadMore}
        />
        {artifacts.error ? (
          <Typography.Text type="danger" style={{ fontSize: 12 }}>
            加载失败：{artifacts.error.message}
            <Button type="link" size="small" onClick={artifacts.reset}>
              重试
            </Button>
          </Typography.Text>
        ) : null}
      </Card>

      <Drawer open={detail !== null} onClose={() => setDetail(null)} width={560}>
        <Typography.Title level={5} style={{ wordBreak: 'break-all' }}>
          {detail?.filename}
        </Typography.Title>
        <Descriptions size="small" column={1} bordered style={{ marginTop: 12 }}>
          <Descriptions.Item label="类型">
            <Tag>{ARTIFACT_KIND_LABEL[detail?.kind as ArtifactKind] ?? detail?.kind}</Tag>
          </Descriptions.Item>
          <Descriptions.Item label="大小">
            <span className="tabular">{detail ? formatBytes(detail.size_bytes) : '—'}</span>
          </Descriptions.Item>
          <Descriptions.Item label="内容类型">{detail?.content_type ?? '—'}</Descriptions.Item>
          <Descriptions.Item label="保留策略">{detail?.retention_class ?? '—'}</Descriptions.Item>
          <Descriptions.Item label="创建时间">
            {detail?.created_at ? new Date(detail.created_at).toLocaleString('zh-CN') : '—'}
          </Descriptions.Item>
          <Descriptions.Item label="关联作业">
            {detail?.job_id ? (
              <a onClick={() => navigate(`/jobs/${detail.job_id}`)}>{detail.job_id}</a>
            ) : (
              '—'
            )}
          </Descriptions.Item>
          <Descriptions.Item label="校验和">
            {detail?.checksum_sha256 ? (
              <Typography.Text
                copyable={{ text: detail.checksum_sha256 }}
                style={{ fontSize: 12, wordBreak: 'break-all' }}
              >
                {detail.checksum_sha256}
              </Typography.Text>
            ) : (
              '—'
            )}
          </Descriptions.Item>
          <Descriptions.Item label="对象键">
            <Typography.Text style={{ fontSize: 12, wordBreak: 'break-all' }}>
              {detail?.object_key ?? '—'}
            </Typography.Text>
          </Descriptions.Item>
        </Descriptions>

        <div className="section-label" style={{ marginTop: 16, marginBottom: 8 }}>
          元数据
        </div>
        {metadataEntries.length === 0 ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            该文件没有登记额外元数据
          </Typography.Text>
        ) : (
          <Descriptions size="small" column={1} bordered>
            {metadataEntries.map(([key, value]) => (
              <Descriptions.Item label={key} key={key}>
                <Typography.Text style={{ fontSize: 12, wordBreak: 'break-all' }}>
                  {typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value)}
                </Typography.Text>
              </Descriptions.Item>
            ))}
          </Descriptions>
        )}
      </Drawer>
    </Page>
  )
}
