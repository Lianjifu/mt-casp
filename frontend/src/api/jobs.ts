/** 任务接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'
import type { JobStatus } from '@/types'

export type JobSubmitRequest = Schemas['JobSubmitRequest']
export type JobSubmitResponse = Schemas['JobSubmitResponse']

export type JobListParams = {
  project_id?: string
  status?: JobStatus[]
  cursor?: string
  limit?: number
}

export function fetchJobs(params: JobListParams = {}) {
  return api.get<Page<Schemas['JobResponse']>>('/api/v1/jobs', { query: params })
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

export function useSubmitJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: JobSubmitRequest) => submitJob(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.jobs() })
    },
  })
}
