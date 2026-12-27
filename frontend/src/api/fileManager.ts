/**
 * 项目文件管理接口。
 *
 * **目录与文件同构**——后端用 `parent_id` 形成树，
 * 前端一次只取一层，靠目录树逐层展开。
 * 一次把整棵树端上来，节点一多就渲染不动了。
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, api, getAccessToken, getTenantId } from './client'
import { queryKeys } from './common'

/** 文件节点。目录与文件同一种结构，靠 `kind` 区分。 */
export interface ProjectFileNode {
  id: string
  name: string
  kind: 'FOLDER' | 'FILE'
  parent_id: string | null
  size_bytes: number
  content_type: string | null
  checksum_sha256: string | null
  created_at: string | null
  updated_at: string | null
}

/** 限时下载地址。 */
export interface DownloadUrl {
  url: string
  expires_in: number
}

export interface FolderCreate {
  name: string
  parent_id?: string | null
}

/** 用 type 而不是 interface——interface 没有隐式索引签名，不能当查询参数传。 */
export type ProjectFilesQuery = {
  parent_id?: string | null
  q?: string
}

/** 列某一层的文件。 */
export function fetchProjectFiles(projectId: string, query: ProjectFilesQuery = {}) {
  return api.get<ProjectFileNode[]>(`/api/v1/projects/${projectId}/files`, { query })
}

/** 新建目录。 */
export function createFolder(projectId: string, payload: FolderCreate) {
  return api.post<ProjectFileNode>(`/api/v1/projects/${projectId}/folders`, payload)
}

/** 改名。 */
export function renameProjectFile(projectId: string, fileId: string, name: string) {
  return api.post<ProjectFileNode>(`/api/v1/projects/${projectId}/files/${fileId}/rename`, { name })
}

/** 删除节点（目录会连子树一起删）。 */
export function deleteProjectFile(projectId: string, fileId: string) {
  return api.delete<void>(`/api/v1/projects/${projectId}/files/${fileId}`)
}

/** 取限时下载地址。 */
export function fetchDownloadUrl(projectId: string, fileId: string) {
  return api.get<DownloadUrl>(`/api/v1/projects/${projectId}/files/${fileId}/download-url`)
}

/**
 * 上传文件。
 *
 * **FormData 不能走 api 客户端**——客户端会把 body 序列化成 JSON，
 * 文件就没了。所以这里自己发 fetch。
 *
 * `Content-Type` 也不能手动设——得让浏览器自己带 multipart 的 boundary，
 * 手写就会缺 boundary，后端解析不出来。
 */
export async function uploadProjectFile(
  projectId: string,
  file: File,
  parentId?: string | null,
): Promise<ProjectFileNode> {
  const form = new FormData()
  form.append('file', file)
  if (parentId) {
    form.append('parent_id', parentId)
  }
  const headers: Record<string, string> = {}
  const token = getAccessToken()
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }
  const tenantId = getTenantId()
  if (tenantId) {
    headers['X-Tenant-Id'] = tenantId
  }
  const response = await fetch(`/api/v1/projects/${projectId}/files`, {
    method: 'POST',
    body: form,
    headers,
  })
  if (!response.ok) {
    throw await toApiError(response)
  }
  return (await response.json()) as ProjectFileNode
}

/** 把错误响应转成 {@link ApiError}——错误体结构与客户端一致。 */
async function toApiError(response: Response): Promise<ApiError> {
  let message = `请求失败（HTTP ${response.status}）`
  let code = 'INTERNAL_ERROR'
  try {
    const payload = (await response.json()) as {
      error?: { code?: string; message?: string; details?: Record<string, unknown> }
    }
    message = payload.error?.message ?? message
    code = payload.error?.code ?? code
  } catch {
    // 响应体不是 JSON——用兜底文案
  }
  return new ApiError(response.status, code, message)
}

export function useProjectFiles(
  projectId: string | undefined,
  parentId: string | null | undefined,
  keyword?: string,
) {
  return useQuery({
    // 关键字也算进 key——同一目录换关键词就该重新拉
    queryKey: [...queryKeys.projectFiles(projectId ?? '', parentId ?? undefined), keyword ?? ''],
    queryFn: () =>
      fetchProjectFiles(projectId as string, {
        parent_id: parentId ?? undefined,
        q: keyword || undefined,
      }),
    enabled: Boolean(projectId),
    staleTime: 10_000,
  })
}

export function useCreateFolder(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: FolderCreate) => createFolder(projectId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['project-files', projectId] })
    },
  })
}

export function useUploadFile(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { file: File; parentId?: string | null }) =>
      uploadProjectFile(projectId, input.file, input.parentId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['project-files', projectId] })
    },
  })
}

export function useRenameFile(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { fileId: string; name: string }) =>
      renameProjectFile(projectId, input.fileId, input.name),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['project-files', projectId] })
    },
  })
}

export function useDeleteFile(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (fileId: string) => deleteProjectFile(projectId, fileId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['project-files', projectId] })
    },
  })
}
