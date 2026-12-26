/**
 * 集群与资源池。
 *
 * **集群令牌只展示一次**——后端返回后前端不再持有，
 * 这里直接提示用户复制。
 */

import { KeyOutlined, PlusOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Form, Input, InputNumber, Modal, Row, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import type { Schemas } from '@/api/client'
import { createCluster, createPool, resetExecutorToken, useClusters, usePools } from '@/api/admin'
import { PageHeader } from '@/components/common/PageHeader'

export function ClustersPage() {
  const { message } = App.useApp()
  const clusters = useClusters()
  const [clusterOpen, setClusterOpen] = useState(false)
  const [poolOpen, setPoolOpen] = useState(false)
  const [targetCluster, setTargetCluster] = useState<string>('')
  const [token, setToken] = useState<string>('')
  const [clusterForm] = Form.useForm()
  const [poolForm] = Form.useForm()

  const pools = usePools(targetCluster || undefined)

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
    <>
      <PageHeader
        title="集群与资源池"
        description="集群接入控制面，资源池定义分区与容量。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setClusterOpen(true)}>
            新建集群
          </Button>
        }
      />
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        {(clusters.data ?? []).map((cluster) => (
          <Col key={cluster.id} xs={24} lg={12}>
            <Card
              size="small"
              title={
                <Space>
                  {cluster.name}
                  <Tag color={cluster.status === 'HEALTHY' ? 'green' : 'default'}>
                    {cluster.status}
                  </Tag>
                </Space>
              }
              extra={
                <Space>
                  <Button size="small" onClick={() => setTargetCluster(cluster.id)}>
                    查看资源池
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
              <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 4 }}>
                标识 {cluster.slug} · 最后心跳{' '}
                {cluster.last_heartbeat_at
                  ? new Date(cluster.last_heartbeat_at).toLocaleString('zh-CN')
                  : '—'}
              </Typography.Paragraph>
              <Space wrap>
                {(cluster.pools ?? []).map((pool) => (
                  <Tag key={pool.id}>
                    {pool.slug} · {pool.partition} · {pool.pool_type}
                  </Tag>
                ))}
              </Space>
            </Card>
          </Col>
        ))}
      </Row>

      {targetCluster ? (
        <Card
          size="small"
          title="资源池"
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
            dataSource={pools.data ?? []}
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
        <pre style={{ padding: 12, background: '#f5f5f5', borderRadius: 4, wordBreak: 'break-all' }}>
          {token}
        </pre>
      </Modal>
    </>
  )
}
