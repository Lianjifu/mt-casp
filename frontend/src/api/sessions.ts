/**
 * 交互式会话接口。
 *
 * **类型取自生成的契约**——后端已经把会话的响应模型放进 OpenAPI，
 * 手写一份只会和契约漂移。
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type InteractiveSessionResponse = Schemas['SessionResponse']
export type SessionCreate = Schemas['SessionCreate']
export type SessionAccess = Schemas['SessionAccessResponse']
export type SessionExecResult = Schemas['SessionExecResponse']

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
    // **会话状态会自己变**——节点到点会被回收，
    // 页面不刷新就还显示"运行中"
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const status = query.state.data?.status
      return status === 'RUNNING' || status === 'PENDING' ? 5_000 : false
    },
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
