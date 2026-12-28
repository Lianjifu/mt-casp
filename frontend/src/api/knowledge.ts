/** 知识库接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, api, getAccessToken, getTenantId } from './client'
import { type Page, queryKeys } from './common'

export interface KnowledgeBase {
  id: string
  tenant_id: string
  slug: string
  name: string
  description: string | null
  status: string
  document_count: number
  created_at: string | null
}

export interface KnowledgeDocument {
  id: string
  knowledge_base_id: string
  title: string
  filename: string | null
  source: string
  content_type: string | null
  size_bytes: number
  status: string
  chunk_count: number
  created_at: string | null
}

export interface KnowledgeChunk {
  id: string
  document_id: string
  ordinal: number
  content: string
  char_count: number
}

export interface KnowledgeHit {
  chunk_id: string
  document_id: string
  document_title: string
  ordinal: number
  snippet: string
  score: number
}

export interface KnowledgeBaseCreate {
  name: string
  slug?: string
  description?: string
}

export function fetchKnowledgeBase(kbId: string) {
  return api.get<KnowledgeBase>(`/api/v1/knowledge-bases/${kbId}`)
}

export function createKnowledgeBase(payload: KnowledgeBaseCreate) {
  return api.post<KnowledgeBase>('/api/v1/knowledge-bases', payload)
}

export function updateKnowledgeBase(
  kbId: string,
  payload: { name?: string; description?: string; status?: string },
) {
  return api.patch<KnowledgeBase>(`/api/v1/knowledge-bases/${kbId}`, payload)
}

export function deleteKnowledgeBase(kbId: string) {
  return api.delete<void>(`/api/v1/knowledge-bases/${kbId}`)
}

export function fetchKnowledgeDocuments(
  kbId: string,
  params?: { cursor?: string; limit?: number },
) {
  return api.get<Page<KnowledgeDocument>>(`/api/v1/knowledge-bases/${kbId}/documents`, {
    query: params,
  })
}

export function createKnowledgeDocument(kbId: string, payload: { title: string; content: string }) {
  return api.post<KnowledgeDocument>(`/api/v1/knowledge-bases/${kbId}/documents`, payload)
}

export function deleteKnowledgeDocument(kbId: string, documentId: string) {
  return api.delete<void>(`/api/v1/knowledge-bases/${kbId}/documents/${documentId}`)
}

export function searchKnowledgeBase(kbId: string, q: string, limit = 10) {
  return api.get<KnowledgeHit[]>(`/api/v1/knowledge-bases/${kbId}/search`, {
    query: { q, limit },
  })
}

/** 取文档的切片——用来展示"这份文档是怎么被切开的"。 */
export function fetchDocumentChunks(kbId: string, documentId: string) {
  return api.get<KnowledgeChunk[]>(
    `/api/v1/knowledge-bases/${kbId}/documents/${documentId}/chunks`,
  )
}

/**
 * 上传文档。
 *
 * **请求体就是文件字节**——不走 multipart，
 * 文件名放查询参数里，少一层编码也少一个依赖。
 */
export async function uploadKnowledgeDocument(
  kbId: string,
  filename: string,
  file: File,
): Promise<KnowledgeDocument> {
  const headers: Record<string, string> = { 'Content-Type': 'application/octet-stream' }
  const token = getAccessToken()
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }
  const tenant = getTenantId()
  if (tenant) {
    headers['X-Tenant-Id'] = tenant
  }
  const response = await fetch(
    `/api/v1/knowledge-bases/${kbId}/documents/upload?filename=${encodeURIComponent(filename)}`,
    { method: 'POST', headers, body: file },
  )
  if (!response.ok) {
    let message = `上传失败（HTTP ${response.status}）`
    try {
      const payload = (await response.json()) as { error?: { message?: string } }
      message = payload.error?.message ?? message
    } catch {
      // 响应不是 JSON——用兜底文案
    }
    throw new ApiError(response.status, 'UPLOAD_FAILED', message)
  }
  return (await response.json()) as KnowledgeDocument
}

export function useKnowledgeBase(kbId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.knowledgeBase(kbId ?? ''),
    queryFn: () => fetchKnowledgeBase(kbId as string),
    enabled: Boolean(kbId),
    staleTime: 30_000,
  })
}

export function useCreateKnowledgeBase() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: KnowledgeBaseCreate) => createKnowledgeBase(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBases() })
    },
  })
}

export function useUpdateKnowledgeBase(kbId: string | undefined) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: { name?: string; description?: string; status?: string }) =>
      updateKnowledgeBase(kbId as string, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBase(kbId ?? '') })
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBases() })
    },
  })
}

export function useDeleteKnowledgeBase() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (kbId: string) => deleteKnowledgeBase(kbId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBases() })
    },
  })
}

export function useKnowledgeDocuments(kbId: string | undefined, params?: { limit?: number }) {
  return useQuery({
    queryKey: [...queryKeys.knowledgeBase(kbId ?? ''), 'documents', params],
    queryFn: () => fetchKnowledgeDocuments(kbId as string, params),
    enabled: Boolean(kbId),
    staleTime: 30_000,
  })
}

export function useCreateKnowledgeDocument(kbId: string | undefined) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: { title: string; content: string }) =>
      createKnowledgeDocument(kbId as string, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBase(kbId ?? '') })
    },
  })
}

export function useDeleteKnowledgeDocument(kbId: string | undefined) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (documentId: string) => deleteKnowledgeDocument(kbId as string, documentId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBase(kbId ?? '') })
    },
  })
}

export function useSearchKnowledgeBase(kbId: string | undefined, q: string) {
  return useQuery({
    queryKey: [...queryKeys.knowledgeBase(kbId ?? ''), 'search', q],
    queryFn: () => searchKnowledgeBase(kbId as string, q),
    enabled: Boolean(kbId) && q.trim().length > 0,
    staleTime: 30_000,
  })
}

export function useUploadKnowledgeDocument(kbId: string | undefined) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { filename: string; file: File }) =>
      uploadKnowledgeDocument(kbId as string, input.filename, input.file),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBase(kbId ?? '') })
    },
  })
}

/** 文档的切片——详情页的"查看切片"用。 */
export function useDocumentChunks(kbId: string | undefined, documentId: string | undefined) {
  return useQuery({
    queryKey: [...queryKeys.knowledgeBase(kbId ?? ''), 'chunks', documentId ?? ''],
    queryFn: () => fetchDocumentChunks(kbId as string, documentId as string),
    enabled: Boolean(kbId) && Boolean(documentId),
    staleTime: 30_000,
  })
}

/**
 * 按 id 改知识库。
 *
 * **列表页一次要改好几个库**——hook 形式的 `useUpdateKnowledgeBase(kbId)`
 * 把 id 绑死在 hook 上，列表里没法逐个用，所以这里让 id 走参数。
 */
export function useUpdateAnyKnowledgeBase() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: {
      kbId: string
      payload: { name?: string; description?: string; status?: string }
    }) => updateKnowledgeBase(input.kbId, input.payload),
    onSuccess: (_result, input) => {
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBase(input.kbId) })
      void client.invalidateQueries({ queryKey: queryKeys.knowledgeBases() })
    },
  })
}
