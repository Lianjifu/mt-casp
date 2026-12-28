/**
 * 交互式会话接口。
 *
 * **类型手写**——接口的响应模型定义在后端路由模块里，
 * openapi 重新生成之前引用不到。
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from './client'
import { type Page, queryKeys } from './common'

export interface InteractiveSessionResponse {
  id: string
  tenant_id: string
  project_id: string
  owner_user_id: string
  name: string
  image: string
  cpu_cores: number
  mem_mb: number
  gpu_count: number
  status: string
  node_name: string | null
  endpoint: string | null
  ssh_port: number | null
  ssh_username: string | null
  error_message: string | null
  expires_at: string | null
  released_at: string | null
  created_at: string | null
}

export interface SessionCreate {
  name: string
  project_id: string
  image?: string
  cpu_cores?: number
  mem_mb?: number
  gpu_count?: number
  partition?: string
  ttl_seconds?: number
}

export interface SessionAccess {
  host: string
  port: number
  username: string
  password: string
}

export interface SessionExecResult {
  stdout: string
  stderr: string
  exit_code: number
  duration_ms: number
}

export function fetchSessions(params?: { cursor?: string; limit?: number; status?: string }) {
  return api.get<Page<InteractiveSessionResponse>>('/api/v1/sessions', { query: params })
}

export function fetchSession(sessionId: string) {
  return api.get<InteractiveSessionResponse>(`/api/v1/sessions/${sessionId}`)
}

export function createSession(payload: SessionCreate) {
  return api.post<InteractiveSessionResponse>('/api/v1/sessions', payload)
}

export function releaseSession(sessionId: string) {
  return api.post<InteractiveSessionResponse>(`/api/v1/sessions/${sessionId}/release`)
}

export function fetchSessionAccess(sessionId: string) {
  // **用 POST 而不是 GET**——取的是一次性口令，
  // 走查询参数会被浏览器与代理缓存下来
  return api.post<SessionAccess>(`/api/v1/sessions/${sessionId}/access`)
}

export function execSession(sessionId: string, payload: { command: string; timeout_seconds?: number }) {
  return api.post<SessionExecResult>(`/api/v1/sessions/${sessionId}/exec`, payload)
}

export function useSessions(params: { cursor?: string; limit?: number; status?: string } = {}) {
  return useQuery({
    queryKey: queryKeys.sessions(params),
    queryFn: () => fetchSessions(params),
    staleTime: 5_000,
    // **有会话在跑就常轮询**——节点到点会被回收，
    // 页面不刷新就看不到状态变化
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const items = query.state.data?.items ?? []
      return items.some((item) => item.status === 'RUNNING' || item.status === 'PENDING') ? 10_000 : false
    },
  })
}

export function useSession(sessionId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.session(sessionId ?? ''),
    queryFn: () => fetchSession(sessionId as string),
    enabled: Boolean(sessionId),
    staleTime: 5_000,
  })
}

export function useCreateSession() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: SessionCreate) => createSession(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['sessions'] })
    },
  })
}

export function useReleaseSession() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (sessionId: string) => releaseSession(sessionId),
    onSuccess: (_data, sessionId) => {
      void client.invalidateQueries({ queryKey: queryKeys.session(sessionId) })
      void client.invalidateQueries({ queryKey: ['sessions'] })
    },
  })
}

export function useExecSession(sessionId: string | undefined) {
  return useMutation({
    mutationFn: (payload: { command: string; timeout_seconds?: number }) =>
      execSession(sessionId as string, payload),
  })
}
