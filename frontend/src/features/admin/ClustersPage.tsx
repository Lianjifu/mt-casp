/**
 * 集群管理。
 *
 * **这一页是"调度与执行"的门面**——集群接进来之后，
 * 还能不能接任务，全看这里的心跳、队列压力与可用软件。
 *
 * **快照是 Executor 上报的**，没上报过就明说"暂无快照"，
 * 不能拿零值假装队列是空的。
 */

import { KeyOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Descriptions, Form, Input, InputNumber, Modal, Row, Space, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'

import type { Schemas } from '@/api/client'
import { createCluster, createPool, resetExecutorToken, useAdminResourcePools, useClusters } from '@/api/admin'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

/** 队列压力 → 百分比。容量未知时不能算比例。 */
function queuePercent(length: number, capacity: number): number | null {
  if (capacity <= 0) {
    return null
  }
  return Math.min(100, Math.round((length / capacity) * 100))
}

export function ClustersPage() {
  const { message } = App.useApp()
  const clusters = useClusters()
  const pools = useAdminResourcePools()
  const [clusterOpen, setClusterOpen] = useState(false)
  const [poolOpen, setPoolOpen] = useState(false)
  const [targetCluster, setTargetCluster] = useState<string>('')
  const [token, setToken] = useState<string>('')
  const [clusterForm] = Form.useForm()
  const [poolForm] = Form.useForm()

  const items = useMemo(() => clusters.data ?? [], [clusters.data])

  const totals = useMemo(() => {
    const healthy = items.filter((cluster) => cluster.status === 'HEALTHY').length
    const queueLength = items.reduce(
      (sum, cluster) => sum + (cluster.snapshot?.queue_length ?? 0),
      0,
    )
    const software = new Set<string>()
    for (const cluster of items) {
      for (const name of cluster.snapshot?.software_available ?? []) {
        software.add(name)
      }
    }
    return { healthy, queueLength, software: software.size }
  }, [items])

  const poolColumns: ColumnsType<Schemas['ResourcePoolResponse']> = [
    { title: '名称', dataIndex: 'name', key: 'name' },
    { title: '分区', dataIndex: 'partition', key: 'partition', width: 120 },
    { title: '类型', dataIndex: 'pool_type', key: 'pool_type', width: 110 },
    {
      title: 'CPU',
      dataIndex: 'total_cpu',
      key: 'total_cpu',
      width: 100,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '内存 (MB)',
      dataIndex: 'total_mem_mb',
      key: 'total_mem_mb',
      width: 120,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: 'GPU',
      dataIndex: 'total_gpu',
      key: 'total_gpu',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
  ]

  async function handleCreateCluster() {
    const values = await clusterForm.validateFields()
    try {
      await createCluster(values)
      message.success('集群已创建')
      setClusterOpen(false)
      clusterForm.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  async function handleCreatePool() {
    const values = await poolForm.validateFields()
    try {
      await createPool(targetCluster, values)
      message.success('资源池已创建')
      setPoolOpen(false)
      poolForm.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  async function handleResetToken(clusterId: string) {
    try {
      const result = await resetExecutorToken(clusterId)
      setToken(result.token ?? '')
    } catch (error) {
      message.error(error instanceof Error ? error.message : '重置令牌失败')
    }
  }

  return (
    <Page
      title="集群管理"
      description="集群接入控制面；心跳、队列压力与可用软件决定还能不能接任务。"
      actions={
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => void clusters.refetch()}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setClusterOpen(true)}>
            新建集群
          </Button>
        </Space>
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <StatCard title="集群" value={items.length} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard
            title="健康"
            value={totals.healthy}
            suffix="个"
            hint={items.length - totals.healthy > 0 ? '其余不健康' : '全部正常'}
          />
        </Col>
        <Col span={6}>
          <StatCard title="队列中作业" value={totals.queueLength} suffix="个" hint="来自最新快照" />
        </Col>
        <Col span={6}>
          <StatCard title="可用软件" value={totals.software} suffix="种" hint="集群上报的模块" />
        </Col>
      </Row>

      {items.length === 0 ? (
        <Card>
          <EmptyState description="还没有集群——先把集群接进来" />
        </Card>
      ) : (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {items.map((cluster) => {
            const snapshot = cluster.snapshot
            const percent = snapshot ? queuePercent(snapshot.queue_length, snapshot.queue_capacity) : null
            return (
              <Card
                key={cluster.id}
                size="small"
                className="app-card"
                title={
                  <Space>
                    <Typography.Text strong>{cluster.name}</Typography.Text>
                    <Tag color={cluster.status === 'HEALTHY' ? 'green' : 'default'}>
                      {cluster.status}
                    </Tag>
                  </Space>
                }
                extra={
                  <Space>
                    <Button size="small" onClick={() => setTargetCluster(cluster.id)}>
                      资源池
                    </Button>
                    <Button
                      size="small"
                      icon={<KeyOutlined />}
                      onClick={() => void handleResetToken(cluster.id)}
                    >
                      重置令牌
                    </Button>
                  </Space>
                }
              >
                <Row gutter={[16, 16]}>
                  <Col xs={24} lg={10}>
                    <Descriptions size="small" column={1} title="接入信息">
                      <Descriptions.Item label="标识">{cluster.slug}</Descriptions.Item>
                      <Descriptions.Item label="最后心跳">
                        {cluster.last_heartbeat_at
                          ? new Date(cluster.last_heartbeat_at).toLocaleString('zh-CN')
                          : '—'}
                      </Descriptions.Item>
                      <Descriptions.Item label="资源池">
                        <Space size={4} wrap>
                          {(cluster.pools ?? []).map((pool) => (
                            <Tag key={pool.id}>
                              {pool.slug} · {pool.partition}
                            </Tag>
                          ))}
                          {(cluster.pools ?? []).length === 0 ? '未配置' : null}
                        </Space>
                      </Descriptions.Item>
                    </Descriptions>
                  </Col>
                  <Col xs={24} lg={8}>
                    <Descriptions size="small" column={1} title="运行快照">
                      <Descriptions.Item label="上报时间">
                        {snapshot ? new Date(snapshot.captured_at).toLocaleString('zh-CN') : '暂无快照'}
                      </Descriptions.Item>
                      <Descriptions.Item label="队列">
                        {snapshot ? (
                          <Space direction="vertical" size={2} style={{ width: '100%' }}>
                            <span className="tabular">
                              {snapshot.queue_length}
                              {snapshot.queue_capacity > 0 ? ` / ${snapshot.queue_capacity}` : ''} 个
                            </span>
                            {percent !== null ? (
                              <ProgressBar percent={percent} />
                            ) : (
                              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                                容量未知——排队压力按中性处理
                              </Typography.Text>
                            )}
                          </Space>
                        ) : (
                          <Typography.Text type="secondary">Executor 还没上报过</Typography.Text>
                        )}
                      </Descriptions.Item>
                      <Descriptions.Item label="可用软件">
                        <Space size={4} wrap>
                          {(snapshot?.software_available ?? []).map((name) => (
                            <Tag key={name} color="blue">
                              {name}
                            </Tag>
                          ))}
                          {snapshot && (snapshot.software_available ?? []).length === 0 ? (
                            <Typography.Text type="secondary">无</Typography.Text>
                          ) : null}
                          {!snapshot ? (
                            <Typography.Text type="secondary">未知</Typography.Text>
                          ) : null}
                        </Space>
                      </Descriptions.Item>
                    </Descriptions>
                  </Col>
                  <Col xs={24} lg={6}>
                    <Descriptions size="small" column={1} title="分区">
                      {(snapshot?.partitions ?? []).length === 0 ? (
                        <Typography.Text type="secondary">
                          {snapshot ? '无分区信息' : '暂无快照'}
                        </Typography.Text>
                      ) : (
                        (snapshot?.partitions ?? []).map((partition, index) => (
                          <Descriptions.Item
                            key={index}
                            label={String(partition.partition ?? '—')}
                          >
                            <Tooltip title={JSON.stringify(partition)}>
                              <span>
                                分配 {Number(partition.allocated_nodes ?? 0)} /{' '}
                                {Number(partition.total_nodes ?? 0)} 节点 ·{' '}
                                {String(partition.state ?? '—')}
                              </span>
                            </Tooltip>
                          </Descriptions.Item>
                        ))
                      )}
                    </Descriptions>
                  </Col>
                </Row>
              </Card>
            )
          })}
        </Space>
      )}

      {targetCluster ? (
        <Card
          size="small"
          title="资源池"
          className="app-card"
          extra={
            <Space>
              <Button size="small" onClick={() => setPoolOpen(true)}>
                新建资源池
              </Button>
              <Button size="small" type="text" onClick={() => setTargetCluster('')}>
                收起
              </Button>
            </Space>
          }
        >
          <Table
            size="small"
            rowKey="id"
            loading={pools.isLoading}
            columns={poolColumns}
            dataSource={(pools.data ?? []).filter((pool) => pool.cluster_id === targetCluster)}
            pagination={false}
          />
        </Card>
      ) : null}

      <Modal
        open={clusterOpen}
        title="新建集群"
        onCancel={() => setClusterOpen(false)}
        onOk={() => void handleCreateCluster()}
        okText="创建"
        cancelText="取消"
      >
        <Form form={clusterForm} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input placeholder="例如：超算 A" />
          </Form.Item>
          <Form.Item name="slug" label="标识" rules={[{ required: true }]}>
            <Input placeholder="hpc-a" />
          </Form.Item>
          <Form.Item name="controller" label="控制节点" rules={[{ required: true }]}>
            <Input placeholder="login-a" />
          </Form.Item>
          <Form.Item name="workspace_root" label="工作目录根" initialValue="/workspace">
            <Input />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        open={poolOpen}
        title="新建资源池"
        onCancel={() => setPoolOpen(false)}
        onOk={() => void handleCreatePool()}
        okText="创建"
        cancelText="取消"
      >
        <Form form={poolForm} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="slug" label="标识" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="partition" label="分区" rules={[{ required: true }]}>
            <Input placeholder="cpu" />
          </Form.Item>
          <Form.Item name="pool_type" label="类型" initialValue="CPU">
            <Input />
          </Form.Item>
          <Form.Item name="total_cpu" label="CPU 核数" initialValue={1000}>
            <InputNumber style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="total_mem_mb" label="内存 (MB)" initialValue={1_000_000}>
            <InputNumber style={{ width: '100%' }} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        open={Boolean(token)}
        title="集群执行代理令牌"
        onCancel={() => setToken('')}
        footer={null}
      >
        <Typography.Paragraph>
          令牌只展示这一次，平台只存它的哈希。把它填到集群侧 Executor 的
          <code> MTCASP_EXECUTOR_TOKEN </code>配置里。
        </Typography.Paragraph>
        <pre style={{ padding: 12, background: 'var(--surface-sunken)', borderRadius: 8, wordBreak: 'break-all' }}>
          {token}
        </pre>
      </Modal>
    </Page>
  )
}

/** 队列压力条。 */
function ProgressBar({ percent }: { percent: number }) {
  const color = percent >= 90 ? 'var(--danger)' : percent >= 70 ? 'var(--warning)' : 'var(--brand-500)'
  return (
    <div
      style={{
        height: 6,
        borderRadius: 999,
        background: 'var(--surface-active)',
        overflow: 'hidden',
        marginTop: 4,
      }}
    >
      <div
        style={{
          width: `${percent}%`,
          height: '100%',
          background: color,
          borderRadius: 999,
          transition: 'width 200ms var(--ease-out)',
        }}
      />
    </div>
  )
}
