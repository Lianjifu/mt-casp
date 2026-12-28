/** 课题组接口。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type GroupCreate = Schemas['GroupCreate']
export type GroupUpdate = Schemas['GroupUpdate']
export type GroupMemberRequest = Schemas['GroupMemberRequest']

export function fetchGroups() {
  return api.get<Page<Schemas['GroupResponse']>>('/api/v1/groups', { query: { limit: 100 } })
}

export function fetchGroup(groupId: string) {
  return api.get<Schemas['GroupResponse']>(`/api/v1/groups/${groupId}`)
}

export function createGroup(payload: GroupCreate) {
  return api.post<Schemas['GroupResponse']>('/api/v1/groups', payload)
}

export function updateGroup(groupId: string, payload: GroupUpdate) {
  return api.patch<Schemas['GroupResponse']>(`/api/v1/groups/${groupId}`, payload)
}

export function deleteGroup(groupId: string) {
  return api.delete<void>(`/api/v1/groups/${groupId}`)
}

export function fetchGroupMembers(groupId: string) {
  return api.get<Schemas['GroupMemberResponse'][]>(`/api/v1/groups/${groupId}/members`)
}

export function addGroupMember(groupId: string, payload: GroupMemberRequest) {
  return api.post<Schemas['GroupMemberResponse']>(`/api/v1/groups/${groupId}/members`, payload)
}

export function removeGroupMember(groupId: string, userId: string) {
  return api.delete<void>(`/api/v1/groups/${groupId}/members/${userId}`)
}

export function useGroups() {
  return useQuery({
    queryKey: queryKeys.groups(),
    queryFn: fetchGroups,
    staleTime: 30_000,
  })
}

export function useGroup(groupId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.group(groupId ?? ''),
    queryFn: () => fetchGroup(groupId as string),
    enabled: Boolean(groupId),
    staleTime: 30_000,
  })
}

export function useCreateGroup() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: GroupCreate) => createGroup(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.groups() })
    },
  })
}

export function useUpdateGroup() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ groupId, payload }: { groupId: string; payload: GroupUpdate }) =>
      updateGroup(groupId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.groups() })
    },
  })
}

export function useDeleteGroup() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (groupId: string) => deleteGroup(groupId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.groups() })
    },
  })
}

export function useGroupMembers(groupId: string | undefined) {
  return useQuery({
    queryKey: ['group-members', groupId ?? ''],
    queryFn: () => fetchGroupMembers(groupId as string),
    enabled: Boolean(groupId),
    staleTime: 30_000,
  })
}
