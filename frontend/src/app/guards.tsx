/**
 * 路由守卫。
 *
 * **三级守卫**：认证 → 租户 → 能力。
 * 前端守卫只负责体验，**不作为安全边界**——后端每次请求都会独立校验。
 */

import type { ReactElement } from 'react'
import { Navigate, useLocation } from 'react-router-dom'

import { useAuthStore, useIsPlatformAdmin } from '@/store/auth'
import type { Capability } from '@/types'

/** 已登录才能进。 */
export function RequireAuth({ children }: { children: ReactElement }) {
  const user = useAuthStore((state) => state.user)
  const sessionState = useAuthStore((state) => state.sessionState)
  const location = useLocation()
  // 会话还没判定完时不能跳登录页——刷新后 store 是空的，
  // 跳早了会把还有效的会话误踢出去。
  if (sessionState === 'unknown') {
    return null
  }
  if (!user) {
    const redirect = encodeURIComponent(location.pathname + location.search)
    return <Navigate to={`/login?redirect=${redirect}`} replace />
  }
  return children
}

/** 必须具备某项能力才能进。 */
export function RequireCapability({
  capability,
  children,
}: {
  capability: Capability
  children: ReactElement
}) {
  const capabilities = useAuthStore((state) => state.capabilities)
  if (!capabilities.includes(capability)) {
    return <Navigate to="/403" replace />
  }
  return children
}

/** 平台管理员专属。 */
export function RequirePlatformAdmin({ children }: { children: ReactElement }) {
  const isAdmin = useIsPlatformAdmin()
  if (!isAdmin) {
    return <Navigate to="/403" replace />
  }
  return children
}

/** 需要选中租户——没有 memberships 的人进不了任何业务页面。 */
export function RequireTenant({ children }: { children: ReactElement }) {
  const currentTenantId = useAuthStore((state) => state.currentTenantId)
  const tenants = useAuthStore((state) => state.tenants)
  if (!currentTenantId && tenants.length === 0) {
    return <Navigate to="/403" replace />
  }
  return children
}
