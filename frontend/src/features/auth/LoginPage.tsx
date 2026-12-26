/**
 * 登录页。
 *
 * **只有账号密码**——后端没有接 OIDC（设计文档里的 `/sso/callback` 不实现）。
 */

import { LockOutlined, UserOutlined } from '@ant-design/icons'
import { Alert, Button, Card, Form, Input, Typography } from 'antd'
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
        background: '#f0f2f5',
      }}
    >
      <Card style={{ width: 380 }} title="登录 mt-casp">
        <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
          多租户算力与作业调度运营平台
        </Typography.Paragraph>
        {error ? (
          <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />
        ) : null}
        <Form<LoginForm> form={form} layout="vertical" onFinish={handleSubmit}>
          <Form.Item
            name="email"
            label="邮箱"
            rules={[{ required: true, message: '请输入邮箱' }]}
          >
            <Input prefix={<UserOutlined />} placeholder="you@example.com" autoComplete="username" />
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
            />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={loading}>
            登录
          </Button>
        </Form>
      </Card>
    </div>
  )
}
