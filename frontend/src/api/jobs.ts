/** 任务接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type QueryValue, type Schemas } from './client'
import { type Page, queryKeys } from './common'
import type { JobStatus } from '@/types'

export type JobSubmitRequest = Schemas['JobSubmitRequest']
export type JobSubmitResponse = Schemas['JobSubmitResponse']

export type JobListParams = {
  project_id?: string
  status?: JobStatus[]
  cursor?: string
  limit?: number
  /** 任务名模糊匹配，也接受完整任务 ID 精确查 */
  q?: string
  /** 页面只要数据做映射时可以不拉 */
  enabled?: boolean
}

export function fetchJobs(params: JobListParams = {}) {
  // **``enabled`` 是前端开关，不是查询条件**——不能当成查询参数发给后端
  const query: Record<string, QueryValue> = { ...params }
  delete query.enabled
  return api.get<Page<Schemas['JobResponse']>>('/api/v1/jobs', { query })
}

export function fetchJob(jobId: string) {
  return api.get<Schemas['JobResponse']>(`/api/v1/jobs/${jobId}`)
}

export function submitJob(payload: JobSubmitRequest) {
  return api.post<JobSubmitResponse>('/api/v1/jobs', payload)
}

export function cancelJob(jobId: string) {
  return api.post<void>(`/api/v1/jobs/${jobId}/cancel`)
}

export function retryJob(jobId: string) {
  return api.post<void>(`/api/v1/jobs/${jobId}/retry`)
}

export function fetchJobEvents(jobId: string) {
  return api.get<Schemas['JobEventResponse'][]>(`/api/v1/jobs/${jobId}/events`)
}

/** 解析结果摘要——任务详情的结果卡数据。 */
export function fetchJobResults(jobId: string) {
  return api.get<Schemas['JobResultSummaryResponse'][]>(`/api/v1/jobs/${jobId}/results`)
}

export function useJobs(params: JobListParams = {}) {
  return useQuery({
    queryKey: queryKeys.jobs(params),
    queryFn: () => fetchJobs(params),
    staleTime: 5_000,
    // 有些页面只要作业名做标签映射，不需要时可以不拉
    enabled: params.enabled !== false,
    // 列表里只要有活跃任务就轮询；页面不可见时暂停
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const items = query.state.data?.items ?? []
      const active = items.some(
        (job) => !['SUCCEEDED', 'FAILED', 'CANCELLED', 'REJECTED'].includes(job.status),
      )
      return active ? 5_000 : false
    },
  })
}

export function useJob(jobId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.job(jobId ?? ''),
    queryFn: () => fetchJob(jobId as string),
    enabled: Boolean(jobId),
    staleTime: 3_000,
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const status = query.state.data?.status
      const terminal = ['SUCCEEDED', 'FAILED', 'CANCELLED', 'REJECTED']
      return status && !terminal.includes(status) ? 4_000 : false
    },
  })
}

export function useJobEvents(jobId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.jobEvents(jobId ?? ''),
    queryFn: () => fetchJobEvents(jobId as string),
    enabled: Boolean(jobId),
    staleTime: 3_000,
  })
}

export function useJobResults(jobId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.jobResults(jobId ?? ''),
    queryFn: () => fetchJobResults(jobId as string),
    enabled: Boolean(jobId),
    staleTime: 5_000,
  })
}

export function useCancelJob(jobId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => cancelJob(jobId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.job(jobId) })
      void client.invalidateQueries({ queryKey: queryKeys.jobs() })
    },
  })
}

export function useRetryJob(jobId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => retryJob(jobId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.job(jobId) })
      void client.invalidateQueries({ queryKey: queryKeys.jobs() })
    },
  })
}

/**
 * 取消任意作业——**作业 ID 由调用时给**。
 *
 * 列表页一次要处理多个作业，绑定了 ID 的 ``useCancelJob`` 在列表里没法逐个用。
 */
export function useCancelAnyJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (jobId: string) => cancelJob(jobId),
    onSuccess: (_data, jobId) => {
      void client.invalidateQueries({ queryKey: queryKeys.job(jobId) })
      void client.invalidateQueries({ queryKey: queryKeys.jobs() })
    },
  })
}

/**
 * 重试任意作业——**作业 ID 由调用时给**。
 *
 * 工作台的"需要处理"列表一行一个作业，重试按钮要能指向不同的作业，
 * 所以这里不能用绑定了 ID 的 ``useRetryJob``。
 */
export function useRetryAnyJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (jobId: string) => retryJob(jobId),
    onSuccess: (_data, jobId) => {
      void client.invalidateQueries({ queryKey: queryKeys.job(jobId) })
      void client.invalidateQueries({ queryKey: queryKeys.jobs() })
    },
  })
}

export function useSubmitJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: JobSubmitRequest) => submitJob(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.jobs() })
    },
  })
}
