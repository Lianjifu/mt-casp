/**
 * 应用装配：Query、主题、国际化、鉴权引导。
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntdApp, ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { useEffect, useMemo } from 'react'

import { ApiError, setUnauthorizedHandler } from '@/api/client'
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
        <AntdApp>{children}</AntdApp>
      </ConfigProvider>
    </QueryClientProvider>
  )
}
