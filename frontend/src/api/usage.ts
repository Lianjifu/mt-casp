/** 用量与成本接口。 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type UsageGroupResponse = Schemas['UsageGroupResponse']
export type UsageRecordResponse = Schemas['UsageRecordResponse']
export type CostEstimateResponse = Schemas['CostEstimateResponse']

/** 后端支持的分组维度。 */
export type UsageGroupBy = 'PROJECT' | 'JOB' | 'MONTH' | 'USER' | 'SOFTWARE'

export type UsageParams = {
  project_id?: string
  from?: string
  to?: string
  group_by?: UsageGroupBy
  /** 是否拉取——前端开关，不是查询条件 */
  enabled?: boolean
}

export type UsageRecordParams = {
  project_id?: string
  from?: string
  to?: string
  cursor?: string
  limit?: number
  /** 按作业过滤——作业详情页要看"这次烧了多少机时" */
  job_id?: string
}

export function fetchUsage(params: UsageParams = {}) {
  // **``enabled`` 是前端开关，不是查询条件**——不能当成查询参数发给后端
  const query = { ...params }
  delete query.enabled
  return api.get<UsageGroupResponse[]>('/api/v1/usage', { query })
}

export function fetchUsageRecords(params: UsageRecordParams = {}) {
  return api.get<Page<UsageRecordResponse>>('/api/v1/usage/records', { query: params })
}

/** 成本估算——按生效期匹配单价。 */
export function fetchUsageCost(
  params: { project_id?: string; on_date?: string; enabled?: boolean } = {},
) {
  // **``enabled`` 是前端开关，不是查询条件**
  const query = { ...params }
  delete query.enabled
  return api.get<CostEstimateResponse>('/api/v1/usage/cost', { query })
}

export async function exportUsage(params: UsageRecordParams = {}): Promise<Blob> {
  const response = await api.get<Response>('/api/v1/usage/export', {
    query: params,
    raw: true,
  })
  return response.blob()
}

export function useUsage(params: UsageParams = {}) {
  return useQuery({
    queryKey: queryKeys.usage(params),
    queryFn: () => fetchUsage(params),
    staleTime: 60_000,
    enabled: params.enabled !== false,
  })
}

export function useUsageRecords(params: UsageRecordParams = {}) {
  return useQuery({
    queryKey: queryKeys.usageRecords(params),
    queryFn: () => fetchUsageRecords(params),
    staleTime: 60_000,
  })
}

export function useUsageCost(
  params: { project_id?: string; on_date?: string; enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: queryKeys.usageCost(params),
    queryFn: () => fetchUsageCost(params),
    staleTime: 60_000,
    enabled: params.enabled !== false,
  })
}
