/** 租户成员目录与成员邀请。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { queryKeys } from './common'

export type InvitationCreate = Schemas['InvitationCreate']
export type TenantUserResponse = Schemas['TenantUserResponse']
export type InvitationResponse = Schemas['InvitationResponse']

export function fetchTenantUsers() {
  return api.get<TenantUserResponse[]>('/api/v1/users')
}

export function fetchReceivedInvitations() {
  return api.get<InvitationResponse[]>('/api/v1/invitations')
}

export function fetchTenantInvitations() {
  return api.get<InvitationResponse[]>('/api/v1/invitations/tenant')
}

export function createInvitation(payload: InvitationCreate) {
  return api.post<InvitationResponse>('/api/v1/invitations', payload)
}

export function acceptInvitation(invitationId: string) {
  return api.post<InvitationResponse>(`/api/v1/invitations/${invitationId}/accept`)
}

export function revokeInvitation(invitationId: string) {
  return api.delete<void>(`/api/v1/invitations/${invitationId}`)
}

/**
 * 用户 ID → 姓名/邮箱 的对照表。
 *
 * **成员表里摆一串 UUID 没人认得出来**——
 * 租户成员就那么些，一次拉全量在前端对一下就行。
 */
export function useUserNames(): Map<string, { display_name: string; email: string }> {
  const users = useTenantUsers()
  const map = new Map<string, { display_name: string; email: string }>()
  for (const user of users.data ?? []) {
    map.set(user.id, { display_name: user.display_name, email: user.email })
  }
  return map
}

export function useTenantUsers() {
  return useQuery({
    queryKey: queryKeys.tenantUsers(),
    queryFn: fetchTenantUsers,
    staleTime: 30_000,
  })
}

export function useReceivedInvitations() {
  return useQuery({
    queryKey: queryKeys.receivedInvitations(),
    queryFn: fetchReceivedInvitations,
    staleTime: 15_000,
  })
}

export function useTenantInvitations() {
  return useQuery({
    queryKey: queryKeys.tenantInvitations(),
    queryFn: fetchTenantInvitations,
    staleTime: 15_000,
  })
}

export function useCreateInvitation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: InvitationCreate) => createInvitation(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.tenantInvitations() })
      void client.invalidateQueries({ queryKey: queryKeys.receivedInvitations() })
    },
  })
}

export function useAcceptInvitation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (invitationId: string) => acceptInvitation(invitationId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.receivedInvitations() })
      void client.invalidateQueries({ queryKey: queryKeys.tenantInvitations() })
      void client.invalidateQueries({ queryKey: queryKeys.tenantUsers() })
    },
  })
}

export function useRevokeInvitation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (invitationId: string) => revokeInvitation(invitationId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.tenantInvitations() })
      void client.invalidateQueries({ queryKey: queryKeys.receivedInvitations() })
    },
  })
}
