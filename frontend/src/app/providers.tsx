/**
 * 应用装配：Query、主题、国际化、鉴权引导。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntdApp, ConfigProvider, Spin, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { useEffect, useMemo } from 'react'

import { fetchCurrentUser } from '@/api/auth'
import { ApiError, getAccessToken, setUnauthorizedHandler } from '@/api/client'
import { DARK_TOKENS, LIGHT_TOKENS } from '@/constants/theme'
import { useAuthStore } from '@/store/auth'
import { resolveTheme, useUiStore } from '@/store/ui'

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
  const systemDark = useUiStore((state) => state.systemDark)
  const setSystemDark = useUiStore((state) => state.setSystemDark)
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

  // **``system`` 模式要实时跟系统**——用户在系统设置里切换，
  // 页面应当立刻跟上，而不是刷新一次才生效。
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) {
      return
    }
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    // **先按当前系统偏好落一次**——监听器只在变化时触发，
    // 首次进入页面不主动设的话，默认值可能与系统不一致。
    setSystemDark(media.matches)
    const onChange = (event: MediaQueryListEvent) => setSystemDark(event.matches)
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [setSystemDark])

  // **必须是布尔**——``resolveTheme`` 返回的是 'light'/'dark' 字符串，
  // 直接拿来当条件判断的话，'light' 也是真值，页面会永远停在暗色。
  const dark = resolveTheme(themeMode, systemDark) === 'dark'
  const tokens = dark ? DARK_TOKENS : LIGHT_TOKENS

  // **CSS 变量靠 ``data-theme`` 切换**——``tokens.css`` 里的变量
  // 与 AntD 的 token 是同一套值，两边必须同时切。
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  }, [dark])

  return (
    <QueryClientProvider client={queryClient}>
      <ConfigProvider
        locale={zhCN}
        theme={{
          algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm,
          token: tokens,
          components: {
            Layout: {
              // 内容区底色交给 CSS 变量，AntD 这层透明即可
              bodyBg: 'transparent',
              headerBg: 'transparent',
              siderBg: 'transparent',
            },
            Card: {
              paddingLG: 20,
            },
            Table: {
              headerBg: 'var(--surface-sunken)',
              headerColor: 'var(--text-secondary)',
              borderColor: 'var(--border-subtle)',
              rowHoverBg: 'var(--surface-hover)',
              cellPaddingBlock: 12,
            },
            Menu: {
              itemBorderRadius: 8,
              itemMarginInline: 8,
              itemHeight: 38,
            },
            Button: {
              fontWeight: 500,
              primaryShadow: 'none',
            },
            Descriptions: {
              labelBg: 'var(--surface-sunken)',
            },
            Statistic: {
              titleFontSize: 12,
            },
          },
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
