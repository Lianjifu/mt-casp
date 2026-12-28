/** 权限矩阵与成员角色。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { queryKeys } from './common'

export type PermissionMatrixResponse = Schemas['PermissionMatrixResponse']
export type PermissionMemberResponse = Schemas['PermissionMemberResponse']
export type MembershipRoleUpdate = Schemas['MembershipRoleUpdate']

export function fetchPermissionMatrix() {
  return api.get<PermissionMatrixResponse>('/api/v1/permissions/matrix')
}

export function fetchPermissionMembers() {
  return api.get<PermissionMemberResponse[]>('/api/v1/permissions/members')
}

export function updateMemberRole(userId: string, payload: MembershipRoleUpdate) {
  return api.put<PermissionMemberResponse>(`/api/v1/permissions/members/${userId}`, payload)
}

export function usePermissionMatrix() {
  return useQuery({
    queryKey: queryKeys.permissionMatrix(),
    queryFn: fetchPermissionMatrix,
    staleTime: 300_000,
  })
}

export function usePermissionMembers() {
  return useQuery({
    queryKey: queryKeys.permissionMembers(),
    queryFn: fetchPermissionMembers,
    staleTime: 30_000,
  })
}

export function useUpdateMemberRole() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ userId, payload }: { userId: string; payload: MembershipRoleUpdate }) =>
      updateMemberRole(userId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.permissionMembers() })
    },
  })
}
