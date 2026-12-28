/** Step1：选择项目。项目是数据边界——只能往自己有权限的项目里提交。 */

import { PlusOutlined } from '@ant-design/icons'
import { Alert, Button, Empty, Select, Space, Typography } from 'antd'

import { useProjects } from '@/api/projects'

interface StepProjectProps {
  value: string | null
  onChange: (projectId: string | null) => void
}

export function StepProject({ value, onChange }: StepProjectProps) {
  const projects = useProjects()
  const items = projects.data?.items ?? []

  if (!projects.isLoading && items.length === 0) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="你还没有可用的项目——先建一个项目再提交作业"
      >
        <Button type="primary" icon={<PlusOutlined />} href="/projects">
          去建项目
        </Button>
      </Empty>
    )
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message="作业挂在项目下——项目是数据与权限的边界。"
        description="只有你在其中有成员身份的项目会出现在这里。"
      />
      <Select
        showSearch
        placeholder="选择项目"
        style={{ width: '100%' }}
        value={value ?? undefined}
        onChange={onChange}
        loading={projects.isLoading}
        options={items.map((project) => ({
          value: project.id,
          label: `${project.name}（${project.slug}）`,
        }))}
      />
      <Typography.Text type="secondary">
        没找到合适的项目？到
        <a href="/projects"> 项目列表 </a>
        新建。
      </Typography.Text>
    </Space>
  )
}
