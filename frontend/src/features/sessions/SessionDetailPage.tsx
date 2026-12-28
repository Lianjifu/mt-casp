/**
 * 交互式会话详情。
 *
 * **三种接入方式都在这一页**——SSH 连接信息给习惯连终端的人，
 * Web 终端给不想配 SSH 的人，命令执行面板给只想跑一条命令的人。
 *
 * **倒计时自己走**——时限到了平台会回收节点，
 * 页面上的秒数要跟着走，否则用户以为还能用。
 *
 * **命令执行与终端分两块输出**——它们是两件事：
 * 命令执行是"跑一条、看结果"，终端是"连进去、一直待着"。
 * 混在一个输出框里，用户分不清哪行是哪来的。
 */

import {
  ArrowLeftOutlined,
  DisconnectOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  PlayCircleOutlined,
  StopOutlined,
} from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  Input,
  Popconfirm,
  Row,
  Space,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import {
  fetchSessionAccess,
  useExecSession,
  useReleaseSession,
  useSession,
} from '@/api/sessions'
import { Page } from '@/components/common/Page'
import { StatusTag } from '@/components/common/StatusTag'
import { useNow } from '@/hooks/useNow'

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
  const release = useReleaseSession()

  // 倒计时：每秒推进一次
  const now = useNow(1_000)

  const [access, setAccess] = useState<{
    host: string
    port: number
    username: string
    password: string
  } | null>(null)
  const [revealPassword, setRevealPassword] = useState(false)
  const [command, setCommand] = useState('')
  const [execOutput, setExecOutput] = useState<string[]>([])
  const [terminalOutput, setTerminalOutput] = useState<string[]>([])
  const [terminalInput, setTerminalInput] = useState('')
  const [connected, setConnected] = useState(false)
  const socketRef = useRef<WebSocket | null>(null)
  const terminalRef = useRef<HTMLDivElement | null>(null)

  // 离开页面要把连接断掉——不然终端进程会一直挂在后台
  useEffect(() => {
    return () => {
      socketRef.current?.close()
      socketRef.current = null
    }
  }, [])

  // 终端输出跟着走——**新行在下面，不自动滚就看不见**
  useEffect(() => {
    const node = terminalRef.current
    if (node) {
      node.scrollTop = node.scrollHeight
    }
  }, [terminalOutput])

  const remaining =
    session?.expires_at && session.status === 'RUNNING'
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
      setTerminalOutput((lines) => [...lines, '已连接到节点终端'])
    }
    socket.onmessage = (event) => {
      let frame: TerminalFrame
      try {
        frame = JSON.parse(String(event.data)) as TerminalFrame
      } catch {
        return
      }
      if (frame.type === 'output' && frame.data) {
        setTerminalOutput((lines) => [...lines, frame.data as string])
      } else if (frame.type === 'exit') {
        setTerminalOutput((lines) => [...lines, `节点进程已退出（${frame.code ?? 0}）`])
        setConnected(false)
      } else if (frame.type === 'error') {
        setTerminalOutput((lines) => [...lines, `错误：${frame.message ?? '未知错误'}`])
        setConnected(false)
      }
    }
    socket.onclose = () => {
      setConnected(false)
    }
    socket.onerror = () => {
      setConnected(false)
      setTerminalOutput((lines) => [...lines, '连接中断'])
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
      setExecOutput((lines) => [
        ...lines,
        `$ ${command}`,
        ...(result.stdout ? result.stdout.split('\n') : []),
        ...(result.stderr ? result.stderr.split('\n') : []),
        `— 退出码 ${result.exit_code} · 耗时 ${result.duration_ms} ms`,
        '',
      ])
    } catch (error) {
      message.error(error instanceof Error ? error.message : '命令执行失败')
    }
  }

  const alive = session?.status === 'RUNNING'

  return (
    <Page
      title={
        <Space>
          {session?.name ?? '交互式会话'}
          {session ? <StatusTag status={session.status} kind="session" /> : null}
        </Space>
      }
      description={
        <Space size={12} wrap>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            镜像 {session?.image ?? '—'}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            创建于{' '}
            {session?.created_at ? new Date(session.created_at).toLocaleString('zh-CN') : '—'}
          </Typography.Text>
          {session?.error_message ? (
            <Typography.Text type="danger" style={{ fontSize: 12 }}>
              {session.error_message}
            </Typography.Text>
          ) : null}
        </Space>
      }
      actions={
        <Space wrap>
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/sessions')}>
            返回列表
          </Button>
          <Button
            type="primary"
            icon={<PlayCircleOutlined />}
            disabled={!alive}
            onClick={() => void handleConnect()}
          >
            连接终端
          </Button>
          {alive ? (
            <Popconfirm
              title="释放这个会话？"
              description="节点上的进程会终止，计算节点随即回收。"
              okText="释放"
              okButtonProps={{ danger: true }}
              cancelText="再想想"
              onConfirm={async () => {
                try {
                  await release.mutateAsync(sessionId as string)
                  message.success('会话已释放')
                  socketRef.current?.close()
                } catch (error) {
                  message.error(error instanceof Error ? error.message : '释放失败')
                }
              }}
            >
              <Button danger icon={<StopOutlined />} loading={release.isPending}>
                释放会话
              </Button>
            </Popconfirm>
          ) : null}
        </Space>
      }
    >
      <div className="job-stage">
        <div className="job-stage__facts">
          <Fact
            label="剩余时限"
            value={
              remaining === null
                ? session?.status === 'RUNNING'
                  ? '—'
                  : '已结束'
                : remaining <= 0
                  ? '已到期'
                  : `${Math.floor(remaining / 60)} 分 ${remaining % 60} 秒`
            }
            urgent={remaining !== null && remaining > 0 && remaining < 600}
          />
          <Fact
            label="节点"
            value={session?.node_name ?? '—'}
            title={session?.node_name ?? undefined}
          />
          <Fact
            label="资源"
            value={`${session?.cpu_cores ?? 0} 核 / ${Math.round((session?.mem_mb ?? 0) / 1024)} GB`}
          />
          <Fact label="接入端口" value={session?.ssh_port ? String(session.ssh_port) : '—'} />
        </div>
      </div>

      <Card
        size="small"
        className="app-card"
        title="SSH 接入"
        style={{ marginBottom: 16 }}
        extra={
          access ? (
            <Button size="small" onClick={() => void loadAccess()}>
              重新取凭据
            </Button>
          ) : (
            <Button size="small" type="primary" onClick={() => void loadAccess()}>
              取接入凭据
            </Button>
          )
        }
      >
        {access ? (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            <Space size={8} wrap>
              <Typography.Text copyable={{ text: access.username }} style={{ fontSize: 13 }}>
                用户 {access.username}
              </Typography.Text>
              <Typography.Text copyable={{ text: access.host }} style={{ fontSize: 13 }}>
                主机 {access.host}
              </Typography.Text>
              <Typography.Text copyable={{ text: String(access.port) }} style={{ fontSize: 13 }}>
                端口 {access.port}
              </Typography.Text>
              <Typography.Text copyable={{ text: access.password }} style={{ fontSize: 13 }}>
                口令{' '}
                {revealPassword ? (
                  access.password
                ) : (
                  <Typography.Text type="secondary">••••••</Typography.Text>
                )}
              </Typography.Text>
              <Button
                type="text"
                size="small"
                icon={revealPassword ? <EyeInvisibleOutlined /> : <EyeOutlined />}
                onClick={() => setRevealPassword((value) => !value)}
              >
                {revealPassword ? '隐藏' : '显示'}
              </Button>
            </Space>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              口令是一次性的，节点回收后失效。
            </Typography.Text>
          </Space>
        ) : (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            凭据不随列表与详情下发——点「取接入凭据」单独取，浏览器不会把它缓存下来。
          </Typography.Text>
        )}
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card
            size="small"
            className="app-card"
            title="命令执行"
            extra={
              execOutput.length > 0 ? (
                <Button size="small" type="link" onClick={() => setExecOutput([])}>
                  清空
                </Button>
              ) : null
            }
          >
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
            <div className="session-console">
              {execOutput.length === 0 ? (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  跑一条命令，结果出在这里。
                </Typography.Text>
              ) : (
                execOutput.map((line, index) => (
                  <div key={index}>{line}</div>
                ))
              )}
            </div>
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
                <Space size={6}>
                  <Tag color="success">已连接</Tag>
                  <Button
                    size="small"
                    icon={<DisconnectOutlined />}
                    onClick={() => socketRef.current?.close()}
                  >
                    断开
                  </Button>
                </Space>
              ) : (
                <Button size="small" icon={<PlayCircleOutlined />} onClick={() => void handleConnect()}>
                  连接
                </Button>
              )
            }
          >
            <div className="session-console session-console--terminal" ref={terminalRef}>
              {terminalOutput.length === 0 ? (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  点「连接终端」接入节点。
                </Typography.Text>
              ) : (
                terminalOutput.map((line, index) => (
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
                disabled={!connected}
              />
              <Button onClick={handleSend} disabled={!connected}>
                发送
              </Button>
            </Space.Compact>
          </Card>
        </Col>
      </Row>
    </Page>
  )
}

/** 页头下的一条事实——**标签小、数字大**。 */
function Fact({
  label,
  value,
  title,
  urgent,
}: {
  label: string
  value: string
  /** 长值的完整内容——悬停看全的 */
  title?: string
  urgent?: boolean
}) {
  const body = (
    <span
      className={
        urgent
          ? 'job-fact__value session-remaining--urgent tabular'
          : 'job-fact__value tabular'
      }
    >
      {value}
    </span>
  )
  return (
    <div className="job-fact">
      <span className="job-fact__label">{label}</span>
      {title ? <Tooltip title={title}>{body}</Tooltip> : body}
    </div>
  )
}
