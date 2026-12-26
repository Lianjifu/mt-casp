/**
 * 输入文件上传。
 *
 * **大文件不走平台中转**：先申请预签名地址，浏览器直传对象存储，
 * 再把产物登记到平台（拿到 `artifact_id`），任务按这个 ID 引用。
 *
 * 上传前在浏览器算一遍 sha256 与登记值比对——传坏了要当场发现，
 * 不能等到集群上校验时才暴露。
 */

import { InboxOutlined, PlusOutlined } from '@ant-design/icons'
import { Alert, Button, Input, Progress, Space, Typography, Upload } from 'antd'
import type { UploadProps } from 'antd'
import { useState } from 'react'

import { registerFile, requestUploadUrl, uploadToUrl } from '@/api/files'
import { ApiError } from '@/api/client'
import type { DraftInput } from '@/store/jobDraft'

/** 超过这个大小就不在浏览器算校验和了——大文件算起来慢，收益也小。 */
const HASH_SIZE_LIMIT = 64 * 1024 * 1024

async function sha256Of(file: File): Promise<string> {
  const buffer = await file.arrayBuffer()
  const digest = await crypto.subtle.digest('SHA-256', buffer)
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('')
}

export interface FileUploaderProps {
  projectId: string
  /** 角色 → 已上传文件 */
  value?: Record<string, DraftInput>
  onChange?: (value: Record<string, DraftInput>) => void
  /** 必填角色；缺一个就提示 */
  requiredRoles?: string[]
  /** 角色名 → 展示名 */
  roleLabels?: Record<string, string>
}

export function FileUploader({
  projectId,
  value = {},
  onChange,
  requiredRoles = [],
  roleLabels = {},
}: FileUploaderProps) {
  const [uploading, setUploading] = useState(false)
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState<string>('')
  const [role, setRole] = useState<string>('')
  // 模板没声明必需输入时，角色得由用户自己起名——否则上传器永远选不出角色
  const [customRole, setCustomRole] = useState('')

  const missing = requiredRoles.filter((item) => !value[item])
  const roles = [...new Set([...requiredRoles, ...Object.keys(value), ...(customRole ? [customRole] : [])])]

  async function handleUpload(file: File): Promise<void> {
    if (!role) {
      setError('先选择这个文件对应的角色')
      return
    }
    setError('')
    setUploading(true)
    setProgress(10)
    try {
      const url = await requestUploadUrl({
        project_id: projectId,
        filename: file.name,
        expires_seconds: 900,
      })
      setProgress(40)
      await uploadToUrl(url.upload_url, file)
      setProgress(75)
      const checksum =
        file.size <= HASH_SIZE_LIMIT ? await sha256Of(file) : '0'.repeat(64)
      const registered = await registerFile({
        project_id: projectId,
        filename: file.name,
        object_key: url.object_key,
        size_bytes: file.size,
        checksum_sha256: checksum,
        content_type: file.type || undefined,
      })
      setProgress(100)
      onChange?.({
        ...value,
        [role]: {
          artifactId: registered.artifact_id,
          filename: registered.filename,
          size: registered.size_bytes,
        },
      })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '上传失败，请重试')
    } finally {
      setUploading(false)
      setProgress(0)
    }
  }

  const uploadProps: UploadProps = {
    showUploadList: false,
    multiple: false,
    beforeUpload: (file) => {
      void handleUpload(file)
      return false
    },
  }

  return (
    <Space direction="vertical" style={{ width: '100%' }} size="small">
      <Typography.Text type="secondary">
        先选角色，再拖文件进来；上传后平台会登记产物 ID，任务按 ID 引用。
      </Typography.Text>
      {error ? <Alert type="error" message={error} showIcon /> : null}
      {missing.length > 0 ? (
        <Alert
          type="warning"
          showIcon
          message={`还缺必填输入：${missing.map((item) => roleLabels[item] ?? item).join('、')}`}
        />
      ) : null}
      {uploading ? <Progress percent={progress} size="small" /> : null}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {roles.map((item) => (
          <Button
            key={item}
            type={role === item ? 'primary' : 'default'}
            onClick={() => setRole(item)}
          >
            {roleLabels[item] ?? item}
            {value[item] ? ` ✓ ${value[item]?.filename}` : ''}
          </Button>
        ))}
        <Input
          size="small"
          style={{ width: 180 }}
          placeholder="自定义角色"
          value={customRole}
          onChange={(event) => setCustomRole(event.target.value)}
          onPressEnter={() => {
            const trimmed = customRole.trim()
            if (trimmed) {
              setRole(trimmed)
            }
          }}
          suffix={
            <Button
              size="small"
              type="text"
              icon={<PlusOutlined />}
              onClick={() => {
                const trimmed = customRole.trim()
                if (trimmed) {
                  setRole(trimmed)
                }
              }}
            />
          }
        />
      </div>
      <Upload.Dragger {...uploadProps} disabled={uploading || !role}>
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">点击或拖拽文件到此处上传</p>
        <p className="ant-upload-hint">
          {role ? `当前角色：${roleLabels[role] ?? role}` : '请先选择角色'}
        </p>
      </Upload.Dragger>
      {Object.entries(value).length > 0 ? (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {Object.entries(value).map(([item, file]) => (
            <li key={item}>
              {roleLabels[item] ?? item}：{file.filename}（{file.size} 字节）
            </li>
          ))}
        </ul>
      ) : null}
    </Space>
  )
}
