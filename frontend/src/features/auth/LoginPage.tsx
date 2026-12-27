/**
 * 登录页。
 *
 * **只有账号密码**——后端没有接 OIDC（设计文档里的 `/sso/callback` 不实现）。
 *
 * **三个登录入口对应三张能力表**：平台管理员管全局、租户管理员管本租户、
 * 租户操作员只管自己的项目。入口不是摆设——``login_as`` 送到后端，
 * 后端校验账号确实持有该身份，不匹配就当场拒掉，
 * 而不是发一个什么都干不了的会话让用户自己猜。
 */

import {
  ApartmentOutlined,
  AuditOutlined,
  CloudServerOutlined,
  LockOutlined,
  SafetyCertificateOutlined,
  TeamOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { Alert, Button, Form, Input, Segmented, Space, Tag, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { type LoginScope, login } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/store/auth'

import type { DemoAccount } from './demoAccounts'

interface LoginForm {
  email: string
  password: string
  /** 租户标识——租户入口要填，平台管理员不用 */
  tenant_slug?: string
}

/** 三个入口各自的文案、字段与落点。 */
interface ScopeConfig {
  key: LoginScope
  label: string
  /** 登录后的落点 */
  landing: string
  title: string
  hint: string
  /** 要不要租户标识字段 */
  needsTenant: boolean
}

const SCOPES: ScopeConfig[] = [
  {
    key: 'PLATFORM_ADMIN',
    label: '平台管理员',
    landing: '/admin/tenants',
    title: '平台管理员登录',
    hint: '管理租户、集群接入、配额与成本口径',
    needsTenant: false,
  },
  {
    key: 'TENANT_ADMIN',
    label: '租户管理员',
    landing: '/',
    title: '租户管理员登录',
    hint: '管理本租户的项目、课题组与共享授权',
    needsTenant: true,
  },
  {
    key: 'TENANT_OPERATOR',
    label: '租户操作员',
    landing: '/',
    title: '租户操作员登录',
    hint: '提交任务、查看结果与本租户用量',
    needsTenant: true,
  },
]

/** 左栏的能力介绍——说的都是平台真做的事，不吹。 */
const FEATURES = [
  {
    icon: <CloudServerOutlined />,
    title: '多集群调度',
    desc: '按资源池容量、队列压力与软件可用性派发，支持排队与退避重试。',
  },
  {
    icon: <SafetyCertificateOutlined />,
    title: '配额与计量',
    desc: '并发、核数、内存、存储与周期核时六个维度卡口，核时来自调度器记账。',
  },
  {
    icon: <AuditOutlined />,
    title: '全链路留痕',
    desc: '每一次状态迁移、产物登记与用量上报都进审计，越权访问同样记录。',
  },
]

export function LoginPage() {
  const [form] = Form.useForm<LoginForm>()
  const [scope, setScope] = useState<LoginScope>('PLATFORM_ADMIN')
  const [error, setError] = useState<string>('')
  const [loading, setLoading] = useState(false)
  const [demoAccounts, setDemoAccounts] = useState<DemoAccount[]>([])
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const setSession = useAuthStore((state) => state.setSession)

  const config = SCOPES.find((item) => item.key === scope) ?? SCOPES[0]

  /**
   * 演示账号只在 ``VITE_DEMO_ACCOUNTS=true`` 时动态加载——
   * 演示口令单独成块，生产构建里既不加载也不存在。
   */
  useEffect(() => {
    if (import.meta.env.VITE_DEMO_ACCOUNTS !== 'true') return
    let cancelled = false
    void import('./demoAccounts').then((mod) => {
      if (!cancelled) setDemoAccounts(mod.DEMO_ACCOUNTS)
    })
    return () => {
      cancelled = true
    }
  }, [])

  /** 登录成功后落地：优先用户带回来的 redirect，其次入口默认落点。 */
  function finishLogin(session: Awaited<ReturnType<typeof login>>, fallback: string) {
    setSession({
      user: session.user,
      tenants: session.tenants,
      capabilities: session.capabilities ?? [],
      // **用后端定的租户**——多租户用户不该被落在随便一个租户上。
      currentTenantId: session.current_tenant_id ?? session.tenants[0]?.id ?? null,
      tokens: session.tokens,
    })
    const redirect = params.get('redirect')
    navigate(redirect ? decodeURIComponent(redirect) : fallback, { replace: true })
  }

  async function doLogin(input: {
    email: string
    password: string
    loginAs: LoginScope
    tenantSlug?: string
  }) {
    setLoading(true)
    setError('')
    try {
      const session = await login({
        email: input.email,
        password: input.password,
        login_as: input.loginAs,
        ...(input.tenantSlug ? { tenant_slug: input.tenantSlug } : {}),
      })
      const target = SCOPES.find((item) => item.key === input.loginAs) ?? SCOPES[0]
      finishLogin(session, target.landing)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '登录失败，请稍后再试')
    } finally {
      setLoading(false)
    }
  }

  async function handleSubmit(values: LoginForm) {
    await doLogin({
      email: values.email,
      password: values.password,
      loginAs: scope,
      tenantSlug: config.needsTenant ? values.tenant_slug : undefined,
    })
  }

  /** 演示账号一键直登：切到对应入口、填好表单、立刻提交。 */
  function handleDemoLogin(account: DemoAccount) {
    setScope(account.scope)
    form.setFieldsValue({
      email: account.email,
      password: account.password,
      tenant_slug: account.tenantSlug,
    })
    void doLogin({
      email: account.email,
      password: account.password,
      loginAs: account.scope,
      tenantSlug: account.tenantSlug,
    })
  }

  /** 切入口时清掉上一个入口填的租户标识——字段含义不一样。 */
  function handleScopeChange(next: LoginScope) {
    setScope(next)
    setError('')
    form.setFieldValue('tenant_slug', undefined)
  }

  return (
    <div className="login-shell">
      <aside className="login-brand">
        <div className="login-brand__top">
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <div className="login-brand__logo">M</div>
            <div>
              <div style={{ fontSize: 16, fontWeight: 650, letterSpacing: '-0.01em' }}>mt-casp</div>
              <div style={{ fontSize: 12, color: 'rgba(203,213,225,0.62)' }}>
                多租户算力与作业调度运营平台
              </div>
            </div>
          </div>
        </div>

        <div className="login-brand__copy">
          <Typography.Title className="login-brand__headline">
            把算力调度变成
            <br />
            一件可预期的事
          </Typography.Title>
          <p className="login-brand__lead">
            从提交任务到回收结果，全过程的排队、计量与留痕都在一处。
          </p>

          <div className="login-brand__features">
            {FEATURES.map((feature) => (
              <div key={feature.title} className="login-brand__feature">
                <div className="login-brand__feature-icon">{feature.icon}</div>
                <div>
                  <div className="login-brand__feature-title">{feature.title}</div>
                  <div className="login-brand__feature-desc">{feature.desc}</div>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="login-brand__foot">
          多租户隔离 · 项目级授权 · 数据不出域
        </div>
      </aside>

      <main className="login-form-pane">
        <div className="login-form-card">
          <div className="login-form-brand">
            <div className="login-form-brand__mark">M</div>
            <div>
              <div style={{ fontSize: 15, fontWeight: 650, letterSpacing: '-0.01em' }}>mt-casp</div>
              <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>算力与作业调度平台</div>
            </div>
          </div>

          <Segmented
            block
            value={scope}
            onChange={(value) => handleScopeChange(value as LoginScope)}
            options={SCOPES.map((item) => ({ label: item.label, value: item.key }))}
            style={{ marginBottom: 28 }}
          />

          <Typography.Title className="login-form-card__title">{config.title}</Typography.Title>
          <div className="login-form-card__hint">{config.hint}</div>

          {error ? (
            <Alert type="error" message={error} showIcon style={{ marginBottom: 18 }} />
          ) : null}

          <Form<LoginForm> form={form} layout="vertical" onFinish={handleSubmit}>
            <Form.Item
              name="email"
              label="邮箱"
              rules={[{ required: true, message: '请输入邮箱' }]}
            >
              <Input
                prefix={<UserOutlined />}
                placeholder="you@example.com"
                autoComplete="username"
                size="large"
              />
            </Form.Item>

            {config.needsTenant ? (
              <Form.Item
                name="tenant_slug"
                label="租户标识"
                extra="你有多个租户身份时，填上要进入的那个"
                rules={[{ required: true, message: '请输入租户标识' }]}
              >
                <Input prefix={<ApartmentOutlined />} placeholder="例如 demo" size="large" />
              </Form.Item>
            ) : null}

            <Form.Item
              name="password"
              label="密码"
              rules={[{ required: true, message: '请输入密码' }]}
            >
              <Input.Password
                prefix={<LockOutlined />}
                placeholder="密码"
                autoComplete="current-password"
                size="large"
              />
            </Form.Item>

            <Button type="primary" htmlType="submit" block loading={loading} size="large">
              登录
            </Button>
          </Form>

          {demoAccounts.length > 0 ? (
            <div className="login-demo">
              <div className="login-demo__head">
                <span className="login-demo__title">演示账号</span>
                <span className="login-demo__desc">点击直接登录，无需输入</span>
              </div>
              {demoAccounts.map((account) => (
                <button
                  key={account.email}
                  type="button"
                  className="login-demo__account"
                  disabled={loading}
                  onClick={() => handleDemoLogin(account)}
                >
                  <div className="login-demo__account-main">
                    <span className="login-demo__account-label">
                      <Tag color="blue" bordered={false}>
                        {account.label}
                      </Tag>
                      <span className="login-demo__account-email">{account.email}</span>
                    </span>
                    <span className="login-demo__account-meta">
                      {account.tenantSlug
                        ? `租户 ${account.tenantSlug} · 密码 ${account.password}`
                        : `密码 ${account.password}`}
                    </span>
                  </div>
                  <span className="login-demo__account-action">一键登录</span>
                </button>
              ))}
            </div>
          ) : null}

          <Space
            size={6}
            style={{ marginTop: 22, fontSize: 12, color: 'var(--text-tertiary)', width: '100%' }}
          >
            <TeamOutlined />
            <span>登录即表示同意平台的服务条款与数据使用规范</span>
          </Space>
        </div>
      </main>
    </div>
  )
}
