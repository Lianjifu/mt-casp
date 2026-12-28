/** 工作流接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type WorkflowRunResponse = Schemas['WorkflowRunResponse']
export type WorkflowStepResponse = Schemas['WorkflowStepResponse']
export type WorkflowCreateRequest = Schemas['WorkflowCreateRequest']
export type WorkflowDefinitionModel = Schemas['WorkflowDefinitionModel']
export type WorkflowStepModel = Schemas['WorkflowStepModel']

export type WorkflowListParams = {
  project_id?: string
  cursor?: string
  limit?: number
}

/** 工作流定义里的一个步骤。 */
export interface WorkflowStepDraft {
  index: number
  template_version_id: string
  name?: string
  parameters?: Record<string, unknown>
  resource_request?: Record<string, unknown>
  depends_on?: number[]
  inputs?: {
    role: string
    from_step: number
    artifact_index?: number
    artifact_filename?: string
  }[]
}

export function fetchWorkflows(params: WorkflowListParams = {}) {
  return api.get<Page<WorkflowRunResponse>>('/api/v1/workflows', { query: params })
}

export function fetchWorkflow(runId: string) {
  return api.get<WorkflowRunResponse>(`/api/v1/workflows/${runId}`)
}

export function fetchWorkflowSteps(runId: string) {
  return api.get<WorkflowStepResponse[]>(`/api/v1/workflows/${runId}/steps`)
}

export function createWorkflow(payload: WorkflowCreateRequest) {
  return api.post<WorkflowRunResponse>('/api/v1/workflows', payload)
}

export function useWorkflows(params: WorkflowListParams = {}) {
  return useQuery({
    queryKey: queryKeys.workflows(params),
    queryFn: () => fetchWorkflows(params),
    staleTime: 5_000,
    // **有工作流在跑就轮询**——步骤在后台推进，状态一直在变
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const items = query.state.data?.items ?? []
      return items.some((item) => item.status === 'RUNNING') ? 5_000 : false
    },
  })
}

export function useWorkflow(runId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.workflow(runId ?? ''),
    queryFn: () => fetchWorkflow(runId as string),
    enabled: Boolean(runId),
    staleTime: 3_000,
    // 编排跑到一半，步骤状态一直在变
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      return query.state.data?.status === 'RUNNING' ? 5_000 : false
    },
  })
}

export function useWorkflowSteps(runId: string | undefined) {
  return useQuery({
    queryKey: [...queryKeys.workflow(runId ?? ''), 'steps'] as const,
    queryFn: () => fetchWorkflowSteps(runId as string),
    enabled: Boolean(runId),
    staleTime: 3_000,
    // 还有步骤没落终态就继续轮询
    refetchInterval: (query) => {
      if (typeof document !== 'undefined' && document.hidden) {
        return false
      }
      const steps = query.state.data ?? []
      const terminal = ['SUCCEEDED', 'FAILED', 'CANCELLED']
      return steps.some((step) => !terminal.includes(step.status)) ? 5_000 : false
    },
  })
}

export function useCreateWorkflow() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: WorkflowCreateRequest) => createWorkflow(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.workflows() })
    },
  })
}
