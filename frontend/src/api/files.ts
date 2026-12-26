/**
 * 文件上传与产物检索。
 *
 * **大文件不走平台中转**——先申请预签名地址，浏览器直传对象存储，
 * 平台只登记元数据与校验和。
 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type FileUploadUrlRequest = Schemas['FileUploadUrlRequest']
export type FileUploadUrlResponse = Schemas['FileUploadUrlResponse']
export type FileRegisterRequest = Schemas['FileRegisterRequest']
export type FileRegisterResponse = Schemas['FileRegisterResponse']
export type BatchDownloadRequest = Schemas['BatchDownloadRequest']
export type BatchDownloadResponse = Schemas['BatchDownloadResponse']

export type ArtifactListParams = {
  project_id?: string
  kind?: string
  job_id?: string
  metadata?: string
  q?: string
  created_after?: string
  created_before?: string
  cursor?: string
  limit?: number
}

export function requestUploadUrl(payload: FileUploadUrlRequest) {
  return api.post<FileUploadUrlResponse>('/api/v1/files/upload-url', payload)
}

export function registerFile(payload: FileRegisterRequest) {
  return api.post<FileRegisterResponse>('/api/v1/files', payload)
}

export function fetchArtifacts(params: ArtifactListParams = {}) {
  return api.get<Page<Schemas['ArtifactResponse']>>('/api/v1/artifacts', { query: params })
}

export function fetchArtifact(artifactId: string) {
  return api.get<Schemas['ArtifactResponse']>(`/api/v1/artifacts/${artifactId}`)
}

/** 批量取下载地址——无权限的条目会被单独列进 skipped。 */
export function requestDownloadUrls(artifactIds: string[], expiresSeconds = 900) {
  return api.post<BatchDownloadResponse>('/api/v1/artifacts/batch-download-urls', {
    artifact_ids: artifactIds,
    expires_seconds: expiresSeconds,
  })
}

/**
 * 把文件直传到预签名地址。
 *
 * 地址可能是平台内部路径（本地对象存储）也可能是 S3 绝对地址——
 * 两种都要能直传。
 */
export async function uploadToUrl(url: string, file: File): Promise<void> {
  const response = await fetch(url, { method: 'PUT', body: file })
  if (!response.ok) {
    throw new Error(`文件上传失败（HTTP ${response.status}）`)
  }
}

/** 拉取预签名地址指向的内容——日志预览用。 */
export async function fetchTextByUrl(url: string): Promise<string> {
  const response = await fetch(url)
  if (!response.ok) {
    throw new Error(`文件下载失败（HTTP ${response.status}）`)
  }
  return response.text()
}

export function useArtifacts(params: ArtifactListParams = {}) {
  return useQuery({
    queryKey: queryKeys.artifacts(params),
    queryFn: () => fetchArtifacts(params),
    staleTime: 30_000,
  })
}
