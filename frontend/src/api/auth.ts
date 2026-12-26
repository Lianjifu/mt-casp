/** 认证相关接口。 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'

export type AuthSession = Schemas['AuthSession']
export type CurrentUserResponse = Schemas['CurrentUserResponse']

export function login(email: string, password: string): Promise<AuthSession> {
  return api.post<AuthSession>('/api/v1/auth/login', { email, password })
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
