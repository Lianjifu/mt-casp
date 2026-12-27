/**
 * 交互式会话详情。
 *
 * **三种接入方式都在这一页**——SSH 连接信息给习惯连终端的人，
 * Web 终端给不想配 SSH 的人，命令执行面板给只想跑一条命令的人。
 *
 * **倒计时自己走**——时限到了平台会回收节点，
 * 页面上的秒数要跟着走，否则用户以为还能用。
 */

import { ArrowLeftOutlined, DisconnectOutlined, PlayCircleOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Input, Row, Space, Tag, Typography } from 'antd'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { fetchSessionAccess, useExecSession, useSession } from '@/api/sessions'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

const STATUS_META: Record<string, { label: string; color: string }> = {
  PENDING: { label: '分配中', color: 'processing' },
  RUNNING: { label: '运行中', color: 'green' },
  EXPIRED: { label: '已过期', color: 'default' },
  RELEASED: { label: '已释放', color: 'default' },
  FAILED: { label: '分配失败', color: 'red' },
}

function statusMeta(status: string) {
  return STATUS_META[status] ?? { label: status, color: 'default' }
}

interface TerminalFrame {
  type: 'output' | 'exit' | 'error'
  data?: string
  code?: number
  message?: string
}

export function SessionDetailPage() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const { sessionId } = useParams<{ sessionId: string }>()
  const query = useSession(sessionId)
  const session = query.data
  const exec = useExecSession(sessionId)

  const [now, setNow] = useState(() => Date.now())
  const [access, setAccess] = useState<{ host: string; port: number; username: string; password: string } | null>(null)
  const [command, setCommand] = useState('')
  const [output, setOutput] = useState<string[]>([])
  const [terminalInput, setTerminalInput] = useState('')
  const [connected, setConnected] = useState(false)
  const socketRef = useRef<WebSocket | null>(null)

  // 倒计时：每秒推进一次
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  // 离开页面要把连接断掉——不然终端进程会一直挂在后台
  useEffect(() => {
    return () => {
      socketRef.current?.close()
      socketRef.current = null
    }
  }, [])

  const remaining = session?.expires_at
    ? Math.max(0, Math.round((new Date(session.expires_at).getTime() - now) / 1000))
    : null

  const loadAccess = useCallback(async () => {
    if (!sessionId) {
      return null
    }
    try {
      const result = await fetchSessionAccess(sessionId)
      setAccess(result)
      return result
    } catch (error) {
      message.error(error instanceof Error ? error.message : '取接入凭据失败')
      return null
    }
  }, [message, sessionId])

  async function handleConnect() {
    const credentials = access ?? (await loadAccess())
    if (!credentials) {
      return
    }
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const socket = new WebSocket(
      `${protocol}://${window.location.host}/api/v1/sessions/${sessionId}/terminal` +
        `?token=${encodeURIComponent(credentials.password)}`,
    )
    socketRef.current = socket
    socket.onopen = () => {
      setConnected(true)
      setOutput((lines) => [...lines, '已连接到节点终端'])
    }
    socket.onmessage = (event) => {
      let frame: TerminalFrame
      try {
        frame = JSON.parse(String(event.data)) as TerminalFrame
      } catch {
        return
      }
      if (frame.type === 'output' && frame.data) {
        setOutput((lines) => [...lines, frame.data as string])
      } else if (frame.type === 'exit') {
        setOutput((lines) => [...lines, `节点进程已退出（${frame.code ?? 0}）`])
        setConnected(false)
      } else if (frame.type === 'error') {
        setOutput((lines) => [...lines, `错误：${frame.message ?? '未知错误'}`])
        setConnected(false)
      }
    }
    socket.onclose = () => {
      setConnected(false)
    }
    socket.onerror = () => {
      setConnected(false)
      setOutput((lines) => [...lines, '连接中断'])
    }
  }

  function handleSend() {
    const socket = socketRef.current
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      message.warning('终端未连接')
      return
    }
    // **换行要一起发**——容器里跑的是 sh，不带换行它只当半行命令
    socket.send(JSON.stringify({ type: 'input', data: `${terminalInput}\n` }))
    setTerminalInput('')
  }

  async function handleExec() {
    if (!command.trim()) {
      return
    }
    try {
      const result = await exec.mutateAsync({ command })
      setOutput((lines) => [
        ...lines,
        `$ ${command}`,
        result.stdout,
        ...(result.stderr ? [result.stderr] : []),
        `— 退出码 ${result.exit_code} · 耗时 ${result.duration_ms} ms`,
      ])
    } catch (error) {
      message.error(error instanceof Error ? error.message : '命令执行失败')
    }
  }

  return (
    <Page
      title={session?.name ?? '交互式会话'}
      description="临时计算节点——SSH 与 Web 终端都在时限内开放，到点自动回收。"
      actions={
        <Space>
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/sessions')}>
            返回列表
          </Button>
          <Button onClick={() => void loadAccess()}>查看接入凭据</Button>
          <Button
            type="primary"
            icon={<PlayCircleOutlined />}
            disabled={session?.status !== 'RUNNING'}
            onClick={() => void handleConnect()}
          >
            连接终端
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard
            title="状态"
            value={session ? statusMeta(session.status).label : '—'}
            hint={session?.error_message ?? undefined}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="剩余时限"
            value={
              remaining === null
                ? '—'
                : remaining <= 0
                  ? '已到期'
                  : `${Math.floor(remaining / 60)} 分 ${remaining % 60} 秒`
            }
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="节点" value={session?.node_name ?? '—'} hint={session?.endpoint ?? undefined} />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="资源"
            value={`${session?.cpu_cores ?? 0} 核 / ${Math.round((session?.mem_mb ?? 0) / 1024)} GB`}
            hint={session?.image}
          />
        </Col>
      </Row>

      <Card size="small" className="app-card" title="SSH 接入" style={{ marginBottom: 16 }}>
        {access ? (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            <Typography.Text>
              <code>ssh -p {access.port} {access.username}@{access.host}</code>
            </Typography.Text>
            <Space size={16} wrap>
              <Typography.Text copyable={{ text: access.password }} style={{ fontSize: 12 }}>
                口令 {access.password}
              </Typography.Text>
            </Space>
          </Space>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            点右上角「查看接入凭据」取节点地址与口令。
          </Typography.Text>
        )}
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card size="small" className="app-card" title="命令执行">
            <Space.Compact style={{ width: '100%', marginBottom: 12 }}>
              <Input
                placeholder="要执行的命令"
                value={command}
                onChange={(event) => setCommand(event.target.value)}
                onPressEnter={() => void handleExec()}
              />
              <Button type="primary" loading={exec.isPending} onClick={() => void handleExec()}>
                执行
              </Button>
            </Space.Compact>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
              单次执行有超时上限，命令跑在节点容器里。
            </Typography.Paragraph>
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card
            size="small"
            className="app-card"
            title="终端"
            extra={
              connected ? (
                <Tag color="green">已连接</Tag>
              ) : (
                <Button
                  size="small"
                  icon={<DisconnectOutlined />}
                  onClick={() => socketRef.current?.close()}
                >
                  断开
                </Button>
              )
            }
          >
            <div
              className="session-terminal"
              style={{
                height: 260,
                overflowY: 'auto',
                padding: 12,
                borderRadius: 8,
                background: 'var(--surface-sunken, rgba(0,0,0,0.04))',
                fontFamily: 'var(--font-mono, monospace)',
                fontSize: 12,
                lineHeight: 1.6,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-all',
              }}
            >
              {output.length === 0 ? (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  点「连接终端」接入节点。
                </Typography.Text>
              ) : (
                output.map((line, index) => (
                  <div key={index}>{line}</div>
                ))
              )}
            </div>
            <Space.Compact style={{ width: '100%', marginTop: 12 }}>
              <Input
                placeholder="输入命令后回车"
                value={terminalInput}
                onChange={(event) => setTerminalInput(event.target.value)}
                onPressEnter={handleSend}
              />
              <Button onClick={handleSend}>发送</Button>
            </Space.Compact>
          </Card>
        </Col>
      </Row>
    </Page>
  )
}
