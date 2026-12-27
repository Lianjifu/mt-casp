/**
 * 登录页。
 *
 * **只有账号密码**——后端没有接 OIDC（设计文档里的 `/sso/callback` 不实现）。
 */

import { LockOutlined, UserOutlined } from '@ant-design/icons'
import { Alert, Button, Form, Input, Typography } from 'antd'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { login } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/store/auth'

interface LoginForm {
  email: string
  password: string
}

export function LoginPage() {
  const [form] = Form.useForm<LoginForm>()
  const [error, setError] = useState<string>('')
  const [loading, setLoading] = useState(false)
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const setSession = useAuthStore((state) => state.setSession)

  async function handleSubmit(values: LoginForm) {
    setLoading(true)
    setError('')
    try {
      const session = await login(values.email, values.password)
      setSession({
        user: session.user,
        tenants: session.tenants,
        capabilities: session.capabilities ?? [],
        currentTenantId: session.tenants[0]?.id ?? null,
        tokens: session.tokens,
      })
      const redirect = params.get('redirect')
      navigate(redirect ? decodeURIComponent(redirect) : '/', { replace: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '登录失败，请稍后再试')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--surface-canvas)',
        padding: 24,
      }}
    >
      <div style={{ width: '100%', maxWidth: 400 }}>
        <div style={{ textAlign: 'center', marginBottom: 28 }}>
          <div
            style={{
              width: 44,
              height: 44,
              borderRadius: 12,
              background: 'linear-gradient(135deg, var(--brand-500), var(--brand-600))',
              display: 'grid',
              placeItems: 'center',
              color: '#fff',
              fontWeight: 700,
              fontSize: 20,
              margin: '0 auto 12px',
            }}
          >
            M
          </div>
          <Typography.Title level={4} className="page-title">
            登录 mt-casp
          </Typography.Title>
          <Typography.Text type="secondary" style={{ fontSize: 13 }}>
            多租户算力与作业调度运营平台
          </Typography.Text>
        </div>

        <div
          className="app-card"
          style={{
            background: 'var(--surface-raised)',
            border: '1px solid var(--border-subtle)',
            borderRadius: 'var(--radius-lg)',
            padding: 24,
            boxShadow: 'var(--shadow-md)',
          }}
        >
          {error ? (
            <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />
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
        </div>

        <Typography.Paragraph
          type="secondary"
          style={{ fontSize: 12, textAlign: 'center', marginTop: 20 }}
        >
          多租户隔离 · 项目级授权 · 全链路审计
        </Typography.Paragraph>
      </div>
    </div>
  )
}
