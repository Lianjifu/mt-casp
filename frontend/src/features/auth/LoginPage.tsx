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
import { Alert, Button, Form, Input, Segmented, Space, Typography } from 'antd'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { type LoginScope, login } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/store/auth'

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
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const setSession = useAuthStore((state) => state.setSession)

  const config = SCOPES.find((item) => item.key === scope) ?? SCOPES[0]

  async function handleSubmit(values: LoginForm) {
    setLoading(true)
    setError('')
    try {
      const session = await login({
        email: values.email,
        password: values.password,
        login_as: scope,
        ...(config.needsTenant && values.tenant_slug
          ? { tenant_slug: values.tenant_slug }
          : {}),
      })
      setSession({
        user: session.user,
        tenants: session.tenants,
        capabilities: session.capabilities ?? [],
        // **用后端定的租户**——多租户用户不该被落在随便一个租户上。
        currentTenantId: session.current_tenant_id ?? session.tenants[0]?.id ?? null,
        tokens: session.tokens,
      })
      const redirect = params.get('redirect')
      navigate(redirect ? decodeURIComponent(redirect) : config.landing, { replace: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '登录失败，请稍后再试')
    } finally {
      setLoading(false)
    }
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
        <div>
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

        <div>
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

        <div style={{ fontSize: 12, color: 'rgba(148,163,184,0.55)' }}>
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
