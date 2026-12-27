/** 管理后台接口——全部要求平台管理员身份。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, ApiError, type Schemas } from './client'
import { type Page, queryKeys } from './common'

export type TenantCreate = Schemas['TenantCreate']
export type TenantUpdate = Schemas['TenantUpdate']
export type ClusterCreate = Schemas['ClusterCreate']
export type ResourcePoolCreate = Schemas['ResourcePoolCreate']
export type QuotaUpdate = Schemas['QuotaUpdate']
export type PriceBookCreate = Schemas['PriceBookCreate']
export type PriceItemCreate = Schemas['PriceItemCreate']
export type TemplatePublish = Schemas['TemplatePublish']
export type DataGrantCreate = Schemas['DataGrantCreate']
export type UserCreate = Schemas['UserCreate']
export type UserUpdate = Schemas['UserUpdate']
export type UserMembershipInput = Schemas['UserMembershipInput']

export function fetchTenants() {
  return api.get<Schemas['TenantResponse'][]>('/api/v1/admin/tenants')
}

export function createTenant(payload: TenantCreate) {
  return api.post<Schemas['TenantResponse']>('/api/v1/admin/tenants', payload)
}

export function fetchTenant(tenantId: string) {
  return api.get<Schemas['TenantResponse']>(`/api/v1/admin/tenants/${tenantId}`)
}

export function updateTenant(tenantId: string, payload: TenantUpdate) {
  return api.patch<Schemas['TenantResponse']>(`/api/v1/admin/tenants/${tenantId}`, payload)
}

export function grantDataAccess(userId: string, payload: DataGrantCreate) {
  return api.post<void>(`/api/v1/admin/users/${userId}/grant-data`, payload)
}

export function fetchClusters() {
  return api.get<Schemas['ClusterSummaryResponse'][]>('/api/v1/admin/clusters')
}

export function createCluster(payload: ClusterCreate) {
  return api.post<Schemas['ClusterSummaryResponse']>('/api/v1/admin/clusters', payload)
}

export function resetExecutorToken(clusterId: string) {
  return api.post<{ token: string }>(`/api/v1/admin/clusters/${clusterId}/executor-token`)
}

export function fetchPools(clusterId: string) {
  return api.get<Schemas['ResourcePoolResponse'][]>(`/api/v1/admin/clusters/${clusterId}/pools`)
}

/** 所有集群下的资源池——管理视角，不按租户白名单过滤。 */
export function fetchAdminResourcePools() {
  return api.get<Schemas['ResourcePoolResponse'][]>('/api/v1/admin/resource-pools')
}

export function createPool(clusterId: string, payload: ResourcePoolCreate) {
  return api.post<Schemas['ResourcePoolResponse']>(
    `/api/v1/admin/clusters/${clusterId}/pools`,
    payload,
  )
}

export function fetchAdminQuota(tenantId: string) {
  return api.get<Schemas['QuotaAdminResponse']>(`/api/v1/admin/quotas/${tenantId}`)
}

export function updateAdminQuota(tenantId: string, payload: QuotaUpdate) {
  return api.put<Schemas['QuotaAdminResponse']>(`/api/v1/admin/quotas/${tenantId}`, payload)
}

export function fetchPriceBooks() {
  return api.get<Schemas['PriceBookResponse'][]>('/api/v1/admin/price-books')
}

export function createPriceBook(payload: PriceBookCreate) {
  return api.post<Schemas['PriceBookResponse']>('/api/v1/admin/price-books', payload)
}

export function addPriceItem(priceBookId: string, payload: PriceItemCreate) {
  return api.post<Schemas['PriceItemResponse']>(
    `/api/v1/admin/price-books/${priceBookId}/items`,
    payload,
  )
}

export function activatePriceBook(priceBookId: string) {
  return api.post<void>(`/api/v1/admin/price-books/${priceBookId}/activate`)
}

export function publishTemplate(payload: TemplatePublish) {
  return api.post<Schemas['mtcasp__interfaces__api__routers__admin_tenants__TemplateResponse']>(
    '/api/v1/admin/templates',
    payload,
  )
}

export function fetchAuditLogs(params: { tenant_id?: string; action?: string; cursor?: string } = {}) {
  return api.get<Page<Schemas['AuditLogResponse']>>('/api/v1/admin/audit-logs', { query: params })
}

// ---- 用户管理 ----

export function fetchUsers(params: { q?: string; tenant_id?: string; cursor?: string } = {}) {
  return api.get<Page<Schemas['UserResponse']>>('/api/v1/admin/users', { query: params })
}

export function createUser(payload: UserCreate) {
  return api.post<Schemas['UserResponse']>('/api/v1/admin/users', payload)
}

export function updateUser(userId: string, payload: UserUpdate) {
  return api.patch<Schemas['UserResponse']>(`/api/v1/admin/users/${userId}`, payload)
}

export function resetUserPassword(userId: string, password: string) {
  return api.put<void>(`/api/v1/admin/users/${userId}/password`, { password })
}

export function deleteUser(userId: string) {
  return api.delete<void>(`/api/v1/admin/users/${userId}`)
}

export function useTenants() {
  return useQuery({ queryKey: queryKeys.adminTenants(), queryFn: fetchTenants, staleTime: 30_000 })
}

export function useTenant(tenantId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.adminTenant(tenantId ?? ''),
    queryFn: () => fetchTenant(tenantId as string),
    enabled: Boolean(tenantId),
    staleTime: 30_000,
  })
}

export function useClusters() {
  return useQuery({
    queryKey: queryKeys.adminClusters(),
    queryFn: fetchClusters,
    staleTime: 10_000,
  })
}

export function usePools(clusterId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.adminPools(clusterId ?? ''),
    queryFn: () => fetchPools(clusterId as string),
    enabled: Boolean(clusterId),
    staleTime: 30_000,
  })
}

export function useAdminResourcePools() {
  return useQuery({
    queryKey: queryKeys.adminResourcePools(),
    queryFn: fetchAdminResourcePools,
    staleTime: 30_000,
  })
}

export function useAdminQuota(tenantId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.adminQuotas(tenantId ?? ''),
    queryFn: async () => {
      try {
        return await fetchAdminQuota(tenantId as string)
      } catch (error) {
        // 租户还没配过额度时后端返回 404——那是「未配置」，不是错误
        if (error instanceof ApiError && error.status === 404) {
          return null
        }
        throw error
      }
    },
    enabled: Boolean(tenantId),
    staleTime: 30_000,
  })
}

export function usePriceBooks() {
  return useQuery({
    queryKey: queryKeys.adminPriceBooks(),
    queryFn: fetchPriceBooks,
    staleTime: 30_000,
  })
}

export function useAuditLogs(params: { tenant_id?: string; action?: string; cursor?: string } = {}) {
  return useQuery({
    queryKey: queryKeys.adminAudit(params),
    queryFn: () => fetchAuditLogs(params),
    staleTime: 30_000,
  })
}

export function useCreateTenant() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: TenantCreate) => createTenant(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminTenants() })
    },
  })
}

export function useCreatePool() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { clusterId: string; payload: ResourcePoolCreate }) =>
      createPool(input.clusterId, input.payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminResourcePools() })
      void client.invalidateQueries({ queryKey: queryKeys.adminClusters() })
    },
  })
}

export function useUpdateAdminQuota(tenantId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: QuotaUpdate) => updateAdminQuota(tenantId, payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminQuotas(tenantId) })
    },
  })
}

export function useCreateUser() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (payload: UserCreate) => createUser(payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminUsers() })
    },
  })
}

export function useUpdateUser() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { userId: string; payload: UserUpdate }) =>
      updateUser(input.userId, input.payload),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminUsers() })
    },
  })
}

export function useResetUserPassword() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { userId: string; password: string }) =>
      resetUserPassword(input.userId, input.password),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminUsers() })
    },
  })
}

export function useDeleteUser() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (userId: string) => deleteUser(userId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.adminUsers() })
    },
  })
}
