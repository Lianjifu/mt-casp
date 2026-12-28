/** 批次接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type BatchCreateRequest = Schemas['BatchCreateRequest']
export type BatchShardInput = Schemas['BatchShardInput']

export type BatchListParams = {
  project_id?: string
  status?: string
  cursor?: string
  limit?: number
}

export function fetchBatches(params: BatchListParams = {}) {
  return api.get<Page<Schemas['BatchResponse']>>('/api/v1/batches', { query: params })
}

export function fetchBatch(batchId: string) {
  return api.get<Schemas['BatchResponse']>(`/api/v1/batches/${batchId}`)
}

export function createBatch(payload: BatchCreateRequest) {
  return api.post<Schemas['BatchResponse']>('/api/v1/batches', payload)
}

export function cancelBatch(batchId: string) {
  return api.post<void>(`/api/v1/batches/${batchId}/cancel`)
}

export function retryFailedBatchJobs(batchId: string) {
  return api.post<void>(`/api/v1/batches/${batchId}/retry_failed`)
}

export function fetchBatchJobs(batchId: string, params: { cursor?: string; limit?: number } = {}) {
  return api.get<Page<Schemas['BatchJobResponse']>>(`/api/v1/batches/${batchId}/jobs`, {
    query: params,
  })
}

export function fetchBatchSummary(batchId: string) {
  return api.get<Schemas['BatchSummaryResponse']>(`/api/v1/batches/${batchId}/summary`)
}

/** 失败原因导出 CSV——后端直接给文件流。 */
export async function exportBatch(batchId: string): Promise<Blob> {
  const response = await api.get<Response>(`/api/v1/batches/${batchId}/export`, { raw: true })
  return response.blob()
}

/** 成功分片的结果打包（ZIP）。 */
export async function fetchBatchResults(batchId: string): Promise<Blob> {
  const response = await api.get<Response>(`/api/v1/batches/${batchId}/results`, { raw: true })
  return response.blob()
}

export function useBatches(params: BatchListParams = {}) {
  return useQuery({
    queryKey: queryKeys.batches(params),
    queryFn: () => fetchBatches(params),
    staleTime: 5_000,
  })
}

export function useBatch(batchId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.batch(batchId ?? ''),
    queryFn: () => fetchBatch(batchId as string),
    enabled: Boolean(batchId),
    staleTime: 3_000,
    // **批次在跑的时候状态一直在变**——分片在后台生成，
    // 页面不刷新就停在"生成中"
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const status = query.state.data?.status
      return status === 'RUNNING' || status === 'CREATING' ? 5_000 : false
    },
  })
}

export function useBatchJobs(batchId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.batchJobs(batchId ?? ''),
    queryFn: () => fetchBatchJobs(batchId as string, { limit: 100 }),
    enabled: Boolean(batchId),
    staleTime: 3_000,
  })
}

export function useBatchSummary(batchId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.batchSummary(batchId ?? ''),
    queryFn: () => fetchBatchSummary(batchId as string),
    enabled: Boolean(batchId),
    staleTime: 5_000,
    // 汇总跟着批次一起走——成功/失败数是它最关心的
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const status = query.state.data?.status
      return status === 'RUNNING' || status === 'CREATING' ? 5_000 : false
    },
  })
}

export function useCreateBatch() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: BatchCreateRequest) => createBatch(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.batches() })
    },
  })
}

export function useCancelBatch(batchId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => cancelBatch(batchId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.batch(batchId) })
      void client.invalidateQueries({ queryKey: queryKeys.batches() })
    },
  })
}

export function useRetryFailedBatchJobs(batchId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => retryFailedBatchJobs(batchId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.batch(batchId) })
      void client.invalidateQueries({ queryKey: queryKeys.batchJobs(batchId) })
    },
  })
}
