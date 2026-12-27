/**
 * 演示账号。
 *
 * **单独一个模块，且只被动态 import**——生产构建不开
 * ``VITE_DEMO_ACCOUNTS`` 时这个文件不会进产物，
 * 演示口令不会跟着上线。
 *
 * 账号由本地环境的 seed 生成（``deploy/dev/local-stack.sh``），
 * 换环境时同步改这里。
 */

import type { LoginScope } from '@/api/auth'

export interface DemoAccount {
  scope: LoginScope
  label: string
  email: string
  password: string
  /** 租户入口要填租户标识 */
  tenantSlug?: string
}

export const DEMO_ACCOUNTS: DemoAccount[] = [
  {
    scope: 'PLATFORM_ADMIN',
    label: '平台管理员',
    email: 'admin@example.com',
    password: 'ChangeMe123!',
  },
  {
    scope: 'TENANT_ADMIN',
    label: '租户管理员',
    email: 'tenant-admin@example.com',
    password: 'ChangeMe123!',
    tenantSlug: 'demo',
  },
  {
    scope: 'TENANT_OPERATOR',
    label: '租户操作员',
    email: 'tenant-operator@example.com',
    password: 'ChangeMe123!',
    tenantSlug: 'demo',
  },
]
