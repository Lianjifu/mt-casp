/** 认证相关接口。 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'

export type AuthSession = Schemas['AuthSession']
export type CurrentUserResponse = Schemas['CurrentUserResponse']

/**
 * 登录身份。
 *
 * **与后端 `LoginScope` 一一对应**——三个入口对应三张能力表，
 * 后端据此校验账号确实持有该身份，不匹配就拒绝。
 */
export const LOGIN_SCOPES = ['PLATFORM_ADMIN', 'TENANT_ADMIN', 'TENANT_OPERATOR'] as const
export type LoginScope = (typeof LOGIN_SCOPES)[number]

export type LoginParams = {
  email: string
  password: string
  /** 以什么身份登录 */
  login_as?: LoginScope
  /** 登录后落在哪个租户——多租户用户不必每次登出再切 */
  tenant_slug?: string
}

export function login(params: LoginParams): Promise<AuthSession> {
  return api.post<AuthSession>('/api/v1/auth/login', params)
}

export function logout(refreshToken: string | null): Promise<void> {
  if (!refreshToken) {
    return Promise.resolve()
  }
  return api.post<void>('/api/v1/auth/logout', { refresh_token: refreshToken })
}

export function fetchCurrentUser(): Promise<CurrentUserResponse> {
  return api.get<CurrentUserResponse>('/api/v1/auth/me')
}

export function changePassword(oldPassword: string, newPassword: string): Promise<void> {
  return api.post<void>('/api/v1/auth/change-password', {
    old_password: oldPassword,
    new_password: newPassword,
  })
}

export function useCurrentUser() {
  return useQuery({
    queryKey: ['auth', 'me'],
    queryFn: fetchCurrentUser,
    staleTime: 60_000,
    retry: false,
  })
}
