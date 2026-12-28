/** 配额接口：租户级与项目级。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { queryKeys } from './common'

export type QuotaResponse = Schemas['QuotaResponse']
export type QuotaUpdate = Schemas['QuotaUpdate']

export function fetchQuotas() {
  return api.get<QuotaResponse>('/api/v1/quotas')
}

export function fetchProjectQuota(projectId: string) {
  return api.get<QuotaResponse>(`/api/v1/quotas/projects/${projectId}`)
}

export function setProjectQuota(projectId: string, payload: QuotaUpdate) {
  return api.put<QuotaResponse>(`/api/v1/quotas/projects/${projectId}`, payload)
}

/**
 * 租户配额。
 *
 * **没有配额读权限就别去问**——接口会 403，
 * 页面上留一条红色报错比什么都不显示更糟。
 */
export function useQuotas(enabled = true) {
  return useQuery({
    queryKey: queryKeys.quotas(),
    queryFn: fetchQuotas,
    enabled,
    staleTime: 30_000,
  })
}

export function useProjectQuota(projectId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.projectQuota(projectId ?? ''),
    queryFn: () => fetchProjectQuota(projectId as string),
    enabled: Boolean(projectId),
    staleTime: 30_000,
  })
}

export function useSetProjectQuota() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ projectId, payload }: { projectId: string; payload: QuotaUpdate }) =>
      setProjectQuota(projectId, payload),
    onSuccess: (_data, variables) => {
      void client.invalidateQueries({ queryKey: queryKeys.projectQuota(variables.projectId) })
      void client.invalidateQueries({ queryKey: queryKeys.quotas() })
    },
  })
}
