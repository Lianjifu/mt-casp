/**
 * 产物与日志。
 *
 * **日志没有专用接口**——日志是 `kind=LOG` 的产物：
 * 这里先列清单，用户点开再按需拉内容（走预签名 URL）。
 */

import { DownloadOutlined, FileTextOutlined } from '@ant-design/icons'
import { App, Button, Card, Empty, Modal, Space, Table, Tabs, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { ArtifactResponse } from '@/api/common'
import { fetchTextByUrl, requestDownloadUrls, useArtifacts } from '@/api/files'
import { EmptyState } from '@/components/common/EmptyState'
import { ARTIFACT_KIND_LABEL, retentionClassLabel } from '@/constants/status'
import type { ArtifactKind } from '@/types'

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export function ArtifactsPanel({ jobId }: { jobId: string }) {
  const { message } = App.useApp()
  const artifacts = useArtifacts({ job_id: jobId, limit: 200 })
  const [preview, setPreview] = useState<{ filename: string; content: string } | null>(null)
  const [previewing, setPreviewing] = useState(false)

  const items = artifacts.data?.items ?? []
  const logs = items.filter((item) => item.kind === 'LOG')
  const others = items.filter((item) => item.kind !== 'LOG')

  async function download(artifact: ArtifactResponse) {
    const result = await requestDownloadUrls([artifact.id])
    if ((result.items ?? []).length === 0) {
      message.warning('没有拿到下载地址——可能没有访问权限')
      return
    }
    window.open((result.items ?? [])[0]?.url, '_blank', 'noopener')
  }

  async function openLog(artifact: ArtifactResponse) {
    setPreviewing(true)
    try {
      const result = await requestDownloadUrls([artifact.id])
      const url = (result.items ?? [])[0]?.url
      if (!url) {
        message.warning('没有拿到下载地址——可能没有访问权限')
        return
      }
      const content = await fetchTextByUrl(url)
      setPreview({ filename: artifact.filename, content })
    } catch (err) {
      message.error(err instanceof Error ? err.message : '读取日志失败')
    } finally {
      setPreviewing(false)
    }
  }

  const columns: ColumnsType<ArtifactResponse> = [
    { title: '文件名', dataIndex: 'filename', key: 'filename' },
    {
      title: '类型',
      dataIndex: 'kind',
      key: 'kind',
      width: 110,
      render: (value: ArtifactKind) => <Tag>{ARTIFACT_KIND_LABEL[value] ?? value}</Tag>,
    },
    {
      title: '大小',
      dataIndex: 'size_bytes',
      key: 'size_bytes',
      width: 110,
      align: 'right',
      render: (value: number) => <span className="tabular">{formatSize(value)}</span>,
    },
    {
      title: '校验和 (sha256)',
      dataIndex: 'checksum_sha256',
      key: 'checksum_sha256',
      render: (value: string) => (
        <Typography.Text code style={{ fontSize: 11 }}>
          {value ? `${value.slice(0, 16)}…` : '—'}
        </Typography.Text>
      ),
    },
    {
      title: '保留策略',
      dataIndex: 'retention_class',
      key: 'retention_class',
      width: 110,
      render: (value: string) => retentionClassLabel(value),
    },
    {
      title: '操作',
      key: 'actions',
      width: 160,
      render: (_, record) => (
        <Space>
          {record.kind === 'LOG' ? (
            <Button
              type="link"
              size="small"
              icon={<FileTextOutlined />}
              onClick={() => void openLog(record)}
            >
              查看
            </Button>
          ) : null}
          <Button
            type="link"
            size="small"
            icon={<DownloadOutlined />}
            onClick={() => void download(record)}
          >
            下载
          </Button>
        </Space>
      ),
    },
  ]

  return (
    <>
      <Tabs
        items={[
          {
            key: 'files',
            label: `结果文件（${others.length}）`,
            children: (
              <Card className="app-card">
                <Table
                  size="small"
                  rowKey="id"
                  loading={artifacts.isLoading}
                  columns={columns}
                  dataSource={others}
                  pagination={false}
                  locale={{ emptyText: <EmptyState description="还没有产物" /> }}
                />
              </Card>
            ),
          },
          {
            key: 'logs',
            label: `日志（${logs.length}）`,
            children: (
              <Card className="app-card">
                <Table
                  size="small"
                  rowKey="id"
                  loading={artifacts.isLoading}
                  columns={columns}
                  dataSource={logs}
                  pagination={false}
                  locale={{
                    emptyText: <Empty description="没有日志文件" image={Empty.PRESENTED_IMAGE_SIMPLE} />,
                  }}
                />
              </Card>
            ),
          },
        ]}
      />
      <Modal
        open={preview !== null}
        title={preview?.filename}
        onCancel={() => setPreview(null)}
        width={900}
        footer={null}
        confirmLoading={previewing}
      >
        <pre className="log-viewer" style={{ maxHeight: '60vh', overflow: 'auto' }}>
          {preview?.content ?? ''}
        </pre>
      </Modal>
    </>
  )
}
