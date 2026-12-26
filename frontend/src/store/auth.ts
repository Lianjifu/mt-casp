/**
 * 身份状态。
 *
 * **能力集合来自后端 `/api/v1/auth/me`**——前端不硬编码角色到能力的映射，
 * 只按下发的集合判断能不能进某个页面。
 */

import { create } from 'zustand'

import type { Schemas } from '@/api/client'
import { clearTokens, setTenantId, setTokens } from '@/api/client'
import type { Capability } from '@/types'

export type UserSummary = Schemas['UserSummary']
export type TenantSummary = Schemas['TenantSummary']

interface AuthState {
  user: UserSummary | null
  tenants: TenantSummary[]
  currentTenantId: string | null
  capabilities: string[]
  /** 令牌过期时刻（毫秒时间戳） */
  expiresAt: number | null
  /**
   * 会话状态。
   *
   * `unknown` 表示还没判定过——页面刚加载时令牌可能还在 sessionStorage 里，
   * 要等 `/auth/me` 回来才知道能不能进。此时守卫不能直接跳登录页。
   */
  sessionState: 'unknown' | 'authenticated' | 'anonymous'
  setSession: (payload: {
    user: UserSummary
    tenants: TenantSummary[]
    capabilities: string[]
    currentTenantId: string | null
    tokens?: { access_token: string; refresh_token?: string; expires_in?: number }
  }) => void
  /** 用 `/auth/me` 的结果恢复会话——刷新页面后 store 是空的，靠它补回来。 */
  restoreSession: (payload: {
    user: UserSummary
    tenants: TenantSummary[]
    capabilities: string[]
    currentTenantId: string | null
  }) => void
  setCurrentTenant: (tenantId: string) => void
  logout: () => void
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  tenants: [],
  currentTenantId: null,
  capabilities: [],
  expiresAt: null,
  sessionState: 'unknown',

  setSession: (payload) => {
    if (payload.tokens) {
      setTokens(payload.tokens.access_token, payload.tokens.refresh_token ?? null)
    }
    const currentTenantId =
      payload.currentTenantId ?? payload.tenants[0]?.id ?? null
    if (currentTenantId) {
      setTenantId(currentTenantId)
    }
    set({
      user: payload.user,
      tenants: payload.tenants,
      currentTenantId,
      capabilities: payload.capabilities,
      expiresAt: payload.tokens?.expires_in
        ? Date.now() + payload.tokens.expires_in * 1000
        : null,
      sessionState: 'authenticated',
    })
  },

  restoreSession: (payload) => {
    const currentTenantId =
      payload.currentTenantId ?? payload.tenants[0]?.id ?? null
    if (currentTenantId) {
      setTenantId(currentTenantId)
    }
    set({
      user: payload.user,
      tenants: payload.tenants,
      currentTenantId,
      capabilities: payload.capabilities,
      sessionState: 'authenticated',
    })
  },

  setCurrentTenant: (tenantId) => {
    setTenantId(tenantId)
    set({ currentTenantId: tenantId })
  },

  logout: () => {
    clearTokens()
    set({
      user: null,
      tenants: [],
      currentTenantId: null,
      capabilities: [],
      expiresAt: null,
      sessionState: 'anonymous',
    })
  },
}))

/** 当前用户是否具备某项能力。 */
export function useHasCapability(capability: Capability): boolean {
  return useAuthStore((state) => state.capabilities.includes(capability))
}

/** 当前租户下的角色。 */
export function useCurrentTenantRole(): string | null {
  const { currentTenantId, tenants } = useAuthStore()
  return tenants.find((tenant) => tenant.id === currentTenantId)?.role ?? null
}

/** 是否平台管理员——管理后台的总开关。 */
export function useIsPlatformAdmin(): boolean {
  return useAuthStore((state) => state.user?.is_platform_admin ?? false)
}

/** 当前身份是否已建立。 */
export function useIsAuthenticated(): boolean {
  return useAuthStore((state) => state.user !== null)
}

export function currentTenant(): TenantSummary | null {
  const { currentTenantId, tenants } = useAuthStore.getState()
  return tenants.find((tenant) => tenant.id === currentTenantId) ?? null
}
