/** 工作流接口。 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { queryKeys } from './common'

export type WorkflowCreateRequest = Schemas['WorkflowCreateRequest']
export type WorkflowRunResponse = Schemas['WorkflowRunResponse']

export function fetchWorkflows() {
  return api.get<Schemas['WorkflowRunResponse'][]>('/api/v1/workflows')
}

export function fetchWorkflow(runId: string) {
  return api.get<WorkflowRunResponse>(`/api/v1/workflows/${runId}`)
}

export function fetchWorkflowSteps(runId: string) {
  return api.get<Schemas['WorkflowStepResponse'][]>(`/api/v1/workflows/${runId}/steps`)
}

export function useWorkflows() {
  return useQuery({
    queryKey: queryKeys.workflows(),
    queryFn: fetchWorkflows,
    staleTime: 30_000,
  })
}

export function useWorkflow(runId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.workflow(runId ?? ''),
    queryFn: () => fetchWorkflow(runId as string),
    enabled: Boolean(runId),
    staleTime: 5_000,
  })
}
