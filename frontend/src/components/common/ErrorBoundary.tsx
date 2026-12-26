/**
 * 路由级错误边界。
 *
 * 单页出错不该拖垮整个应用——错误里带 request_id 便于报障。
 */

import { Button, Result } from 'antd'
import { Component, type ErrorInfo, type ReactNode } from 'react'

interface Props {
  children: ReactNode
}

interface State {
  error: Error | null
}

export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    // 留一条 console 记录，方便开发期定位
    console.error('render_error', error, info.componentStack)
  }

  override render(): ReactNode {
    const { error } = this.state
    if (!error) {
      return this.props.children
    }
    const requestId = (error as { requestId?: string }).requestId
    return (
      <Result
        status="error"
        title="页面出错了"
        subTitle={
          requestId
            ? `请求标识：${requestId}（把它给到运维就能定位）`
            : '刷新页面重试；若持续出现，请联系管理员。'
        }
        extra={
          <Button type="primary" onClick={() => window.location.reload()}>
            刷新页面
          </Button>
        }
      />
    )
  }
}
