/** 403 页。 */

import { Button, Result } from 'antd'
import { useNavigate } from 'react-router-dom'

export function ForbiddenPage() {
  const navigate = useNavigate()
  return (
    <Result
      status="403"
      title="没有访问权限"
      subTitle="你的账号在当前租户下没有这项能力。若确实需要，请联系租户管理员或平台管理员开通。"
      extra={
        <Button type="primary" onClick={() => navigate('/')}>
          返回工作台
        </Button>
      }
    />
  )
}
