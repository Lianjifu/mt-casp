/**
 * 资源池管理。
 *
 * **资源池是调度的落点**——任务最终派到某个集群的某个池。
 * 池的容量直接决定"还能不能再接一个任务"，所以容量要显眼。
 */

import { PlusOutlined } from '@ant-design/icons'
import { App, Button, Card, Col, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo, useState } from 'react'

import { useAdminResourcePools, useClusters, useCreatePool } from '@/api/admin'
import { useAuthStore } from '@/store/auth'
import { EmptyState } from '@/components/common/EmptyState'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

/** 池容量 → 人类可读。 */
function formatMem(mb: number): string {
  if (mb >= 1024 * 1024) return `${(mb / 1024 / 1024).toFixed(1)} TB`
  if (mb >= 1024) return `${(mb / 1024).toFixed(0)} GB`
  return `${mb} MB`
}

export function ResourcePoolsPage() {
  const { message } = App.useApp()
  const pools = useAdminResourcePools()
  const clusters = useClusters()
  const createPoolMutation = useCreatePool()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm()
  const capabilities = useAuthStore((state) => state.capabilities)
  const canManage = capabilities.includes('cluster.manage')

  const items = useMemo(() => pools.data ?? [], [pools.data])

  const totals = useMemo(
    () =>
      items.reduce(
        (acc, pool) => ({
          cpu: acc.cpu + pool.total_cpu,
          mem: acc.mem + pool.total_mem_mb,
          gpu: acc.gpu + pool.total_gpu,
        }),
        { cpu: 0, mem: 0, gpu: 0 },
      ),
    [items],
  )

  const clusterName = useMemo(() => {
    const map = new Map<string, string>()
    for (const cluster of clusters.data ?? []) {
      map.set(cluster.id, cluster.name)
    }
    return map
  }, [clusters.data])

  const columns: ColumnsType<(typeof items)[number]> = [
    {
      title: '资源池',
      dataIndex: 'name',
      key: 'name',
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{value}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
            {record.slug}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: '集群',
      dataIndex: 'cluster_id',
      key: 'cluster_id',
      width: 160,
      render: (value: string) => clusterName.get(value) ?? value.slice(0, 8),
    },
    {
      title: '分区',
      dataIndex: 'partition',
      key: 'partition',
      width: 110,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: '类型',
      dataIndex: 'pool_type',
      key: 'pool_type',
      width: 90,
      render: (value: string) => (
        <Tag color={value === 'GPU' ? 'purple' : 'blue'}>{value}</Tag>
      ),
    },
    {
      title: 'CPU',
      dataIndex: 'total_cpu',
      key: 'total_cpu',
      width: 110,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '内存',
      dataIndex: 'total_mem_mb',
      key: 'total_mem_mb',
      width: 120,
      align: 'right',
      render: (value: number) => <span className="tabular">{formatMem(value)}</span>,
    },
    {
      title: 'GPU',
      dataIndex: 'total_gpu',
      key: 'total_gpu',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
    {
      title: '权重',
      dataIndex: 'weight',
      key: 'weight',
      width: 90,
      align: 'right',
      render: (value: number) => <span className="tabular">{value}</span>,
    },
  ]

  async function handleCreate() {
    const values = await form.validateFields()
    const { cluster_id: clusterId, ...payload } = values
    try {
      await createPoolMutation.mutateAsync({ clusterId, payload })
      message.success('资源池已创建')
      setOpen(false)
      form.resetFields()
    } catch (error) {
      message.error(error instanceof Error ? error.message : '创建失败')
    }
  }

  return (
    <Page
      title="资源池管理"
      description="资源池定义集群里的分区与容量；调度时按池容量与权重选落点。"
      actions={
        canManage ? (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建资源池
          </Button>
        ) : null
      }
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <StatCard title="资源池" value={items.length} suffix="个" />
        </Col>
        <Col span={6}>
          <StatCard title="总 CPU" value={totals.cpu} suffix="核" />
        </Col>
        <Col span={6}>
          <StatCard title="总内存" value={formatMem(totals.mem)} />
        </Col>
        <Col span={6}>
          <StatCard title="总 GPU" value={totals.gpu} suffix="卡" />
        </Col>
      </Row>

      <Card size="small" className="app-card">
        <Table
          size="small"
          rowKey="id"
          loading={pools.isLoading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{ emptyText: <EmptyState description="还没有资源池" /> }}
        />
      </Card>

      <Modal
        open={open}
        title="新建资源池"
        onCancel={() => setOpen(false)}
        onOk={() => void handleCreate()}
        confirmLoading={createPoolMutation.isPending}
        okText="创建"
        cancelText="取消"
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item
            name="cluster_id"
            label="集群"
            rules={[{ required: true, message: '请选择集群' }]}
          >
            <Select
              placeholder="选择集群"
              options={(clusters.data ?? []).map((cluster) => ({
                value: cluster.id,
                label: cluster.name,
              }))}
            />
          </Form.Item>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: '请输入名称' }]}>
            <Input placeholder="例如：CPU 池" />
          </Form.Item>
          <Form.Item name="slug" label="标识" rules={[{ required: true, message: '请输入标识' }]}>
            <Input placeholder="cpu-pool" />
          </Form.Item>
          <Form.Item name="partition" label="分区" rules={[{ required: true, message: '请输入分区' }]}>
            <Input placeholder="cpu" />
          </Form.Item>
          <Form.Item name="pool_type" label="类型" initialValue="CPU">
            <Select
              options={[
                { value: 'CPU', label: 'CPU' },
                { value: 'GPU', label: 'GPU' },
              ]}
            />
          </Form.Item>
          <Form.Item name="total_cpu" label="CPU 核数" initialValue={1000}>
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="total_mem_mb" label="内存 (MB)" initialValue={1_000_000}>
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="total_gpu" label="GPU 卡数" initialValue={0}>
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
          <Form.Item name="weight" label="权重" initialValue={100}>
            <InputNumber style={{ width: '100%' }} min={0} />
          </Form.Item>
        </Form>
      </Modal>
    </Page>
  )
}
