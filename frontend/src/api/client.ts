/**
 * API 客户端。
 *
 * **统一在这里处理错误与鉴权**，页面不直接调 fetch：
 * - 响应非 2xx → 抛出 {@link ApiError}，带上后端的错误码与 request_id；
 * - 401 → 自动用刷新令牌换新访问令牌并重放一次原请求，刷新失败才登出；
 * - 租户头由 `X-Tenant-Id` 注入，页面不自己拼。
 *
 * 令牌存 sessionStorage（降低 XSS 后的持久化风险），不落 localStorage。
 */

import type { components } from './schema'

export type Schemas = components['schemas']

export const ACCESS_TOKEN_KEY = 'mtcasp.access_token'
export const REFRESH_TOKEN_KEY = 'mtcasp.refresh_token'
export const TENANT_KEY = 'mtcasp.tenant_id'

/** 后端错误体。 */
interface ErrorPayload {
  error?: {
    code?: string
    message?: string
    details?: Record<string, unknown>
    request_id?: string
  }
}

export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly details: Record<string, unknown>
  readonly requestId: string

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    requestId = '',
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
    this.requestId = requestId
  }

  /** 字段级错误：后端 422 的 details.fields。 */
  get fieldErrors(): Record<string, string> {
    const fields = this.details['fields']
    if (fields && typeof fields === 'object' && !Array.isArray(fields)) {
      return fields as Record<string, string>
    }
    return {}
  }
}

export class UnauthorizedError extends ApiError {
  constructor(message = '未登录或登录已过期') {
    super(401, 'UNAUTHORIZED', message)
    this.name = 'UnauthorizedError'
  }
}

export class IdempotencyConflictError extends ApiError {
  constructor(message = '幂等键对应的内容与已有作业不一致') {
    super(409, 'IDEMPOTENCY_KEY_CONFLICT', message)
    this.name = 'IdempotencyConflictError'
  }
}

/** 触发登出的回调，由 Auth store 注入。 */
type UnauthorizedHandler = () => void

let unauthorizedHandler: UnauthorizedHandler | null = null
let refreshing: Promise<boolean> | null = null

export function setUnauthorizedHandler(handler: UnauthorizedHandler): void {
  unauthorizedHandler = handler
}

export function getAccessToken(): string | null {
  return sessionStorage.getItem(ACCESS_TOKEN_KEY)
}

export function setTokens(accessToken: string, refreshToken: string | null): void {
  sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken)
  if (refreshToken) {
    sessionStorage.setItem(REFRESH_TOKEN_KEY, refreshToken)
  }
}

export function clearTokens(): void {
  sessionStorage.removeItem(ACCESS_TOKEN_KEY)
  sessionStorage.removeItem(REFRESH_TOKEN_KEY)
}

export function getRefreshToken(): string | null {
  return sessionStorage.getItem(REFRESH_TOKEN_KEY)
}

export function getTenantId(): string | null {
  return sessionStorage.getItem(TENANT_KEY)
}

export function setTenantId(tenantId: string): void {
  sessionStorage.setItem(TENANT_KEY, tenantId)
}

export type QueryValue = string | number | boolean | undefined | null | (string | number)[]

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  query?: Record<string, QueryValue>
  headers?: Record<string, string>
  /** 是否带鉴权头，默认 true */
  auth?: boolean
  /** 需要租户头，默认 true */
  tenant?: boolean
  /** 返回原始 Response（下载场景） */
  raw?: boolean
  signal?: AbortSignal
}

function buildUrl(path: string, query?: Record<string, QueryValue>): string {
  if (!query) {
    return path
  }
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') {
      continue
    }
    if (Array.isArray(value)) {
      // 数组参数要重复出现同一个键（`status=A&status=B`），不能拼成逗号串
      for (const item of value) {
        params.append(key, String(item))
      }
      continue
    }
    params.append(key, String(value))
  }
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

async function toApiError(response: Response): Promise<ApiError> {
  let payload: ErrorPayload = {}
  try {
    payload = (await response.clone().json()) as ErrorPayload
  } catch {
    payload = {}
  }
  const error = payload.error ?? {}
  const code = error.code ?? defaultCode(response.status)
  const message = error.message ?? defaultMessage(response.status)
  return new ApiError(
    response.status,
    code,
    message,
    error.details ?? {},
    error.request_id ?? response.headers.get('x-request-id') ?? '',
  )
}

function defaultCode(status: number): string {
  if (status === 401) return 'UNAUTHORIZED'
  if (status === 403) return 'FORBIDDEN'
  if (status === 404) return 'NOT_FOUND'
  if (status === 409) return 'CONFLICT'
  if (status === 422) return 'VALIDATION_ERROR'
  if (status === 429) return 'RATE_LIMITED'
  return 'INTERNAL_ERROR'
}

function defaultMessage(status: number): string {
  if (status === 401) return '未登录或登录已过期'
  if (status === 403) return '没有访问权限'
  if (status === 404) return '资源不存在'
  if (status === 409) return '操作冲突'
  if (status === 422) return '参数校验未通过'
  if (status === 429) return '请求过于频繁，请稍后再试'
  return `请求失败（HTTP ${status}）`
}

/** 用刷新令牌换新的访问令牌。并发调用共享同一个 Promise。 */
async function refreshAccessToken(): Promise<boolean> {
  if (refreshing) {
    return refreshing
  }
  const refreshToken = getRefreshToken()
  if (!refreshToken) {
    return false
  }
  refreshing = (async () => {
    try {
      const response = await fetch('/api/v1/auth/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      })
      if (!response.ok) {
        return false
      }
      const body = (await response.json()) as {
        tokens?: { access_token?: string; refresh_token?: string }
      }
      const accessToken = body.tokens?.access_token
      if (!accessToken) {
        return false
      }
      setTokens(accessToken, body.tokens?.refresh_token ?? null)
      return true
    } catch {
      return false
    } finally {
      refreshing = null
    }
  })()
  return refreshing
}

async function rawRequest(path: string, options: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = { ...(options.headers ?? {}) }
  if (options.auth !== false) {
    const token = getAccessToken()
    if (token) {
      headers['Authorization'] = `Bearer ${token}`
    }
  }
  if (options.tenant !== false) {
    const tenantId = getTenantId()
    if (tenantId) {
      headers['X-Tenant-Id'] = tenantId
    }
  }
  const hasBody = options.body !== undefined && options.body !== null
  if (hasBody && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }
  return fetch(buildUrl(path, options.query), {
    method: options.method ?? 'GET',
    headers,
    body: hasBody ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  })
}

/** 发一次请求，失败抛 {@link ApiError}。401 会先尝试刷新令牌再重放一次。 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  let response = await rawRequest(path, options)
  if (response.status === 401 && options.auth !== false) {
    const refreshed = await refreshAccessToken()
    if (refreshed) {
      response = await rawRequest(path, options)
    } else {
      clearTokens()
      unauthorizedHandler?.()
      throw new UnauthorizedError()
    }
  }
  if (!response.ok) {
    throw await toApiError(response)
  }
  if (options.raw) {
    return response as unknown as T
  }
  if (response.status === 204) {
    return undefined as T
  }
  const text = await response.text()
  if (!text) {
    return undefined as T
  }
  return JSON.parse(text) as T
}

export const api = {
  get: <T>(path: string, options: RequestOptions = {}) => request<T>(path, { ...options, method: 'GET' }),
  post: <T>(path: string, body?: unknown, options: RequestOptions = {}) =>
    request<T>(path, { ...options, method: 'POST', body }),
  put: <T>(path: string, body?: unknown, options: RequestOptions = {}) =>
    request<T>(path, { ...options, method: 'PUT', body }),
  patch: <T>(path: string, body?: unknown, options: RequestOptions = {}) =>
    request<T>(path, { ...options, method: 'PATCH', body }),
  delete: <T>(path: string, options: RequestOptions = {}) =>
    request<T>(path, { ...options, method: 'DELETE' }),
}

/** 拼出查询串——下载链接需要带完整 URL 时用。 */
export function queryString(query: Record<string, QueryValue>): string {
  return buildUrl('', query).replace(/^\?/, '')
}
