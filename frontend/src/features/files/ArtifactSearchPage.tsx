/**
 * 科研数据检索。
 *
 * **结果边界由后端强制**——检索范围限定在用户可见的项目内，
 * 注入别的租户或项目的 ID 只会得到空结果。
 */

import { DownloadOutlined, SearchOutlined } from '@ant-design/icons'
import { App, Button, Card, DatePicker, Drawer, Input, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { ArtifactResponse } from '@/api/common'
import { requestDownloadUrls, useArtifacts } from '@/api/files'
import { useProjects } from '@/api/projects'
import { EmptyState } from '@/components/common/EmptyState'
import { PageHeader } from '@/components/common/PageHeader'
import { ARTIFACT_KIND_LABEL } from '@/constants/status'
import type { ArtifactKind } from '@/types'

const KINDS: ArtifactKind[] = ['INPUT', 'OUTPUT', 'LOG', 'CHECKPOINT', 'RESULT_SUMMARY']

export function ArtifactSearchPage() {
  const { message } = App.useApp()
  const projects = useProjects()
  const [projectId, setProjectId] = useState<string | undefined>()
  const [kind, setKind] = useState<string | undefined>()
  const [keyword, setKeyword] = useState('')
  const [metadata, setMetadata] = useState('')
  const [range, setRange] = useState<[string, string] | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [detail, setDetail] = useState<ArtifactResponse | null>(null)

  const artifacts = useArtifacts({
    project_id: projectId,
    kind,
    q: keyword || undefined,
    metadata: metadata || undefined,
    created_after: range?.[0],
    created_before: range?.[1],
    limit: 100,
  })

  const hasFilter = Boolean(projectId || kind || keyword || metadata || range)

  async function handleBatchDownload() {
    if (selected.length === 0) {
      return
    }
    try {
      const result = await requestDownloadUrls(selected)
      for (const ticket of result.items ?? []) {
        window.open(ticket.url, '_blank', 'noopener')
      }
      if ((result.skipped ?? []).length > 0) {
        message.warning(`${(result.skipped ?? []).length} 个文件没有访问权限，已跳过`)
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
      width: 110,
      align: 'right',
      render: (value: number) => (
        <span className="tabular">{(value / 1024 / 1024).toFixed(2)} MB</span>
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
              const result = await requestDownloadUrls([record.id])
              const url = (result.items ?? [])[0]?.url
              if (url) {
                window.open(url, '_blank', 'noopener')
              } else {
                message.warning('没有拿到下载地址——可能没有访问权限')
              }
            }}
          >
            下载
          </Button>
        </Space>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="科研数据"
        description="按项目、类型、文件名与结构化元数据检索；边界由后端按可见项目强制。"
        extra={
          <Button
            type="primary"
            icon={<DownloadOutlined />}
            disabled={selected.length === 0}
            onClick={() => void handleBatchDownload()}
          >
            批量下载（{selected.length}）
          </Button>
        }
      />
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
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
          <Input
            prefix={<SearchOutlined />}
            placeholder="文件名模糊匹配"
            allowClear
            style={{ width: 240 }}
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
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
            <Button
              type="link"
              onClick={() => {
                setProjectId(undefined)
                setKind(undefined)
                setKeyword('')
                setMetadata('')
                setRange(null)
              }}
            >
              清除筛选
            </Button>
          ) : null}
        </Space>
      </Card>
      <Card size="small">
        <Table
          size="small"
          rowKey="id"
          loading={artifacts.isLoading}
          columns={columns}
          dataSource={artifacts.data?.items ?? []}
          pagination={{ pageSize: 20 }}
          rowSelection={{
            selectedRowKeys: selected,
            onChange: (keys) => setSelected(keys.map((key) => String(key))),
          }}
          locale={{
            emptyText: (
              <EmptyState
                filtered={hasFilter}
                onClearFilters={() => {
                  setProjectId(undefined)
                  setKind(undefined)
                  setKeyword('')
                  setMetadata('')
                  setRange(null)
                }}
              />
            ),
          }}
        />
      </Card>
      <Drawer open={detail !== null} onClose={() => setDetail(null)} width={520}>
        <Typography.Title level={5}>{detail?.filename}</Typography.Title>
        <Typography.Paragraph type="secondary">
          校验和 {detail?.checksum_sha256}
        </Typography.Paragraph>
        <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, fontSize: 12 }}>
          {JSON.stringify(detail?.metadata ?? {}, null, 2)}
        </pre>
      </Drawer>
    </>
  )
}
