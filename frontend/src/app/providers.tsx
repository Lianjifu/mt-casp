/**
 * 应用装配：Query、主题、国际化、鉴权引导。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntdApp, ConfigProvider, Spin, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { useEffect, useMemo } from 'react'

import { fetchCurrentUser } from '@/api/auth'
import { ApiError, getAccessToken, setUnauthorizedHandler } from '@/api/client'
import { BRAND_COLOR } from '@/constants/theme'
import { useAuthStore } from '@/store/auth'
import { useUiStore } from '@/store/ui'

/**
 * 统一的查询客户端。
 *
 * **默认不重试 4xx**——参数错了重试多少次都一样；
 * 5xx 才重试，且退避。
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (failureCount, error) => {
          if (error instanceof ApiError && error.status < 500) {
            return false
          }
          return failureCount < 2
        },
        refetchOnWindowFocus: false,
      },
    },
  })
}

export function AppProviders({ children }: { children: React.ReactNode }) {
  const queryClient = useMemo(() => createQueryClient(), [])
  const themeMode = useUiStore((state) => state.themeMode)
  const logout = useAuthStore((state) => state.logout)

  // 刷新令牌也失效时，后端会返回 401——这时登出并回登录页
  useEffect(() => {
    setUnauthorizedHandler(() => {
      logout()
      const redirect = encodeURIComponent(window.location.pathname + window.location.search)
      if (!window.location.pathname.startsWith('/login')) {
        window.location.assign(`/login?redirect=${redirect}`)
      }
    })
  }, [logout])

  const dark = themeMode === 'dark'

  return (
    <QueryClientProvider client={queryClient}>
      <ConfigProvider
        locale={zhCN}
        theme={{
          algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm,
          token: { colorPrimary: BRAND_COLOR, borderRadius: 6 },
        }}
      >
        <AntdApp>
          <SessionBootstrap />
          {children}
        </AntdApp>
      </ConfigProvider>
    </QueryClientProvider>
  )
}

/**
 * 会话引导。
 *
 * **令牌在 sessionStorage、身份在内存 store**——刷新页面时 store 会清空，
 * 所以启动时要拿还在的令牌去问一次 `/auth/me`，把身份补回来，
 * 否则用户每刷新一次就被踢回登录页。
 */
function SessionBootstrap() {
  const sessionState = useAuthStore((state) => state.sessionState)
  const restoreSession = useAuthStore((state) => state.restoreSession)
  const logout = useAuthStore((state) => state.logout)

  useEffect(() => {
    if (sessionState !== 'unknown') {
      return
    }
    if (!getAccessToken()) {
      logout()
      return
    }
    let cancelled = false
    void fetchCurrentUser()
      .then((me) => {
        if (!cancelled) {
          restoreSession({
            user: me.user,
            tenants: me.tenants,
            capabilities: me.capabilities ?? [],
            currentTenantId: me.current_tenant_id ?? me.tenants[0]?.id ?? null,
          })
        }
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return
        }
        // 令牌过期且刷新失败：401 已由 client 处理，其余错误同样按未登录处理
        if (error instanceof ApiError && error.status < 500) {
          logout()
        }
      })
    return () => {
      cancelled = true
    }
  }, [sessionState, restoreSession, logout])

  if (sessionState === 'unknown') {
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        <Spin size="large" />
        <div style={{ marginTop: 12, color: '#999' }}>正在恢复会话…</div>
      </div>
    )
  }
  return null
}
