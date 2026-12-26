/** 项目与项目成员接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type ProjectCreate = Schemas['ProjectCreate']
export type ProjectUpdate = Schemas['ProjectUpdate']
export type ProjectMemberRequest = Schemas['ProjectMemberRequest']
export type ProjectShareRequest = Schemas['ProjectShareRequest']

export function fetchProjects(params?: { cursor?: string; limit?: number }) {
  return api.get<Page<Schemas['ProjectResponse']>>('/api/v1/projects', { query: params })
}

export function fetchProject(projectId: string) {
  return api.get<Schemas['ProjectResponse']>(`/api/v1/projects/${projectId}`)
}

export function createProject(payload: ProjectCreate) {
  return api.post<Schemas['ProjectResponse']>('/api/v1/projects', payload)
}

export function updateProject(projectId: string, payload: ProjectUpdate) {
  return api.patch<Schemas['ProjectResponse']>(`/api/v1/projects/${projectId}`, payload)
}

export function fetchProjectMembers(projectId: string) {
  return api.get<Schemas['ProjectMemberResponse'][]>(`/api/v1/projects/${projectId}/members`)
}

export function addProjectMember(projectId: string, payload: ProjectMemberRequest) {
  return api.post<Schemas['ProjectMemberResponse']>(`/api/v1/projects/${projectId}/members`, payload)
}

export function removeProjectMember(projectId: string, userId: string) {
  return api.delete<void>(`/api/v1/projects/${projectId}/members/${userId}`)
}

export function fetchProjectShares(projectId: string) {
  return api.get<Schemas['ProjectShareResponse'][]>(`/api/v1/projects/${projectId}/groups`)
}

export function shareProject(projectId: string, payload: ProjectShareRequest) {
  return api.post<Schemas['ProjectShareResponse']>(`/api/v1/projects/${projectId}/groups`, payload)
}

export function revokeProjectShare(projectId: string, groupId: string) {
  return api.delete<void>(`/api/v1/projects/${projectId}/groups/${groupId}`)
}

export function useProjects() {
  return useQuery({
    queryKey: queryKeys.projects(),
    queryFn: () => fetchProjects({ limit: 100 }),
    staleTime: 30_000,
  })
}

export function useProject(projectId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.project(projectId ?? ''),
    queryFn: () => fetchProject(projectId as string),
    enabled: Boolean(projectId),
    staleTime: 30_000,
  })
}

export function useProjectMembers(projectId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.projectMembers(projectId ?? ''),
    queryFn: () => fetchProjectMembers(projectId as string),
    enabled: Boolean(projectId),
    staleTime: 30_000,
  })
}

export function useProjectShares(projectId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.projectShares(projectId ?? ''),
    queryFn: () => fetchProjectShares(projectId as string),
    enabled: Boolean(projectId),
    staleTime: 30_000,
  })
}

export function useUpdateProject(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: ProjectUpdate) => updateProject(projectId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.project(projectId) })
      void client.invalidateQueries({ queryKey: queryKeys.projects() })
    },
  })
}

export function useCreateProject() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: ProjectCreate) => createProject(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.projects() })
    },
  })
}

export function useAddProjectMember(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: ProjectMemberRequest) => addProjectMember(projectId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.projectMembers(projectId) })
    },
  })
}

export function useRemoveProjectMember(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (userId: string) => removeProjectMember(projectId, userId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.projectMembers(projectId) })
    },
  })
}

export function useShareProject(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: ProjectShareRequest) => shareProject(projectId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.projectShares(projectId) })
    },
  })
}

export function useRevokeProjectShare(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (groupId: string) => revokeProjectShare(projectId, groupId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.projectShares(projectId) })
    },
  })
}
