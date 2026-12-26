/** 修改密码。改密后端会吊销该用户的全部会话——这里直接回登录页。 */

import { Alert, Button, Card, Form, Input, Typography } from 'antd'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { changePassword } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/store/auth'

interface ChangePasswordForm {
  old_password: string
  new_password: string
  confirm: string
}

export function ChangePasswordPage() {
  const [form] = Form.useForm<ChangePasswordForm>()
  const [error, setError] = useState<string>('')
  const [loading, setLoading] = useState(false)
  const navigate = useNavigate()
  const logout = useAuthStore((state) => state.logout)

  async function handleSubmit(values: ChangePasswordForm) {
    setLoading(true)
    setError('')
    try {
      await changePassword(values.old_password, values.new_password)
      logout()
      navigate('/login', { replace: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '修改失败，请稍后再试')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{ display: 'flex', justifyContent: 'center', paddingTop: 48 }}>
      <Card title="修改密码" style={{ width: 420 }}>
        <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
          修改成功后，所有已登录会话都会被吊销，需要重新登录。
        </Typography.Paragraph>
        {error ? (
          <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />
        ) : null}
        <Form<ChangePasswordForm> form={form} layout="vertical" onFinish={handleSubmit}>
          <Form.Item name="old_password" label="当前密码" rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Form.Item
            name="new_password"
            label="新密码"
            rules={[{ required: true, min: 8, message: '密码至少 8 位' }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="confirm"
            label="确认新密码"
            dependencies={['new_password']}
            rules={[
              { required: true },
              ({ getFieldValue }) => ({
                validator: (_, value) =>
                  !value || getFieldValue('new_password') === value
                    ? Promise.resolve()
                    : Promise.reject(new Error('两次输入的密码不一致')),
              }),
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={loading} block>
            提交
          </Button>
        </Form>
      </Card>
    </div>
  )
}
