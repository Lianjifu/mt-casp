/**
 * 权限管理。
 *
 * **权限是能力集合，不是角色名**——后端按能力鉴权，
 * 角色只是能力的打包方式。这里把两者都摊开：
 * 上半是"每个角色给什么能力"，下半是"谁拿到了什么角色"。
 *
 * **矩阵是只读的**——角色到能力的映射是后端的策略，
 * 改了会改变全平台鉴权，不是在页面上点两下的事。
 */

import { LockOutlined, TeamOutlined } from '@ant-design/icons'
import { Card, Col, Row, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'

import { useGroups } from '@/api/groups'
import { useProjects } from '@/api/projects'
import { useAuthStore } from '@/store/auth'
import { CAPABILITIES, PROJECT_ROLES, TENANT_ROLES } from '@/types'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

/** 能力 → 中文名。与后端 `Capability` 一一对应。 */
const CAPABILITY_LABEL: Record<string, string> = {
  'tenant.manage': '租户管理',
  'group.manage': '课题组管理',
  'project.read': '项目读取',
  'project.write': '项目写入',
  'project.manage_members': '项目成员管理',
  'job.read': '作业读取',
  'job.submit': '作业提交',
  'job.cancel': '作业取消',
  'job.retry': '作业重试',
  'batch.create': '批次创建',
  'file.read': '文件读取',
  'file.write': '文件写入',
  'quota.read': '配额读取',
  'usage.read': '用量读取',
  'template.read': '模板读取',
  'template.manage': '模板管理',
  'resource.read': '资源读取',
  'cluster.manage': '集群管理',
  'price.manage': '单价簿管理',
}

/** 角色 → 中文名。 */
const ROLE_LABEL: Record<string, string> = {
  TENANT_ADMIN: '租户管理员',
  PROJECT_ADMIN: '项目管理员',
  RESEARCHER: '研究者',
  AUDITOR: '审计员',
  VIEWER: '只读',
  LEADER: '组长',
  MEMBER: '组员',
}

/**
 * 角色 → 能力。
 *
 * **这里只列"这个角色比同层其他角色多什么"**——
 * 后端的能力映射是叠加的（租户角色 + 项目角色 + 组角色 + 共享级别），
 * 一张平表说不清。前端展示的这份是给人看的速查表，
 * 精确判定仍以后端为准。
 */
const ROLE_CAPABILITIES: Record<string, string[]> = {
  TENANT_ADMIN: [
    'tenant.manage',
    'group.manage',
    'project.read',
    'project.write',
    'project.manage_members',
    'job.read',
    'job.submit',
    'job.cancel',
    'job.retry',
    'batch.create',
    'file.read',
    'file.write',
    'quota.read',
    'usage.read',
    'template.read',
    'resource.read',
  ],
  PROJECT_ADMIN: [
    'project.write',
    'project.manage_members',
    'job.read',
    'job.submit',
    'job.cancel',
    'job.retry',
    'batch.create',
    'file.read',
    'file.write',
    'usage.read',
  ],
  RESEARCHER: [
    'project.read',
    'job.read',
    'job.submit',
    'job.cancel',
    'batch.create',
    'file.read',
    'file.write',
    'usage.read',
  ],
  AUDITOR: ['project.read', 'job.read', 'file.read', 'template.read', 'quota.read', 'usage.read'],
  VIEWER: ['project.read', 'job.read', 'file.read', 'template.read'],
  LEADER: ['group.manage', 'project.read', 'job.read', 'job.submit', 'file.read'],
  MEMBER: ['project.read', 'job.read', 'job.submit', 'file.read'],
}

export function PermissionsPage() {
  const navigate = useNavigate()
  const capabilities = useAuthStore((state) => state.capabilities)
  const user = useAuthStore((state) => state.user)
  const groups = useGroups()
  const projects = useProjects()

  const myCapabilities = useMemo(
    () => [...capabilities].sort((a, b) => a.localeCompare(b)),
    [capabilities],
  )

  const matrixRows = useMemo(
    () =>
      [...TENANT_ROLES, ...PROJECT_ROLES].map((role, index) => ({
        key: `${role}-${index}`,
        scope: TENANT_ROLES.includes(role as (typeof TENANT_ROLES)[number])
          ? '租户级'
          : '项目级',
        role,
        label: ROLE_LABEL[role] ?? role,
        capabilities: ROLE_CAPABILITIES[role] ?? [],
      })),
    [],
  )

  const matrixColumns: ColumnsType<(typeof matrixRows)[number]> = [
    { title: '层级', dataIndex: 'scope', key: 'scope', width: 90 },
    {
      title: '角色',
      dataIndex: 'label',
      key: 'label',
      width: 130,
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{value}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
            {record.role}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: '能力',
      dataIndex: 'capabilities',
      key: 'capabilities',
      render: (value: string[]) => (
        <Space size={4} wrap>
          {value.map((capability) => (
            <Tag key={capability}>{CAPABILITY_LABEL[capability] ?? capability}</Tag>
          ))}
        </Space>
      ),
    },
  ]

  return (
    <Page
      title="权限管理"
      description="角色是能力的打包方式，后端按能力鉴权。这里给出速查表与当前身份的实际能力。"
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col span={8}>
          <StatCard
            title="能力总数"
            value={CAPABILITIES.length}
            suffix="项"
            hint="平台定义的能力码"
            icon={<LockOutlined style={{ color: 'var(--text-tertiary)' }} />}
          />
        </Col>
        <Col span={8}>
          <StatCard
            title="我拥有"
            value={myCapabilities.length}
            suffix="项"
            hint={user?.is_platform_admin ? '平台管理员：默认全部能力' : '按角色与授权解析'}
          />
        </Col>
        <Col span={8}>
          <StatCard
            title="可见课题组"
            value={groups.data?.items.length ?? 0}
            suffix="个"
            hint="课题组是授权维度，不是数据边界"
            icon={<TeamOutlined style={{ color: 'var(--text-tertiary)' }} />}
          />
        </Col>
      </Row>

      <Row gutter={[16, 16]}>
        <Col span={14}>
          <Card size="small" title="角色与能力" className="app-card">
            <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
              权限是叠加的——租户角色、项目角色、课题组角色与跨组共享级别共同决定
              最终能力集。下表是各角色单独的速查。
            </Typography.Paragraph>
            <Table
              size="small"
              rowKey="key"
              columns={matrixColumns}
              dataSource={matrixRows}
              pagination={false}
            />
          </Card>
        </Col>
        <Col span={10}>
          <Space direction="vertical" size="middle" style={{ width: '100%' }}>
            <Card size="small" title="我当前的能力" className="app-card">
              {myCapabilities.length === 0 ? (
                <Typography.Text type="secondary">没有任何能力</Typography.Text>
              ) : (
                <Space size={4} wrap>
                  {myCapabilities.map((capability) => (
                    <Tag key={capability} color="blue">
                      {CAPABILITY_LABEL[capability] ?? capability}
                    </Tag>
                  ))}
                </Space>
              )}
            </Card>

            <Card
              size="small"
              title="项目成员"
              className="app-card"
              extra={
                <a onClick={() => navigate('/projects')}>管理项目</a>
              }
            >
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                {(projects.data?.items ?? []).slice(0, 8).map((project) => (
                  <a
                    key={project.id}
                    onClick={() => navigate(`/projects/${project.id}`)}
                    style={{ display: 'block' }}
                  >
                    {project.name}
                  </a>
                ))}
                {(projects.data?.items ?? []).length === 0 ? (
                  <Typography.Text type="secondary">还没有项目</Typography.Text>
                ) : null}
              </Space>
            </Card>

            <Card
              size="small"
              title="课题组成员"
              className="app-card"
              extra={
                <a onClick={() => navigate('/admin/groups')}>管理课题组</a>
              }
            >
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                {(groups.data?.items ?? []).slice(0, 8).map((group) => (
                  <a
                    key={group.id}
                    onClick={() => navigate('/admin/groups')}
                    style={{ display: 'block' }}
                  >
                    {group.name}
                    <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 8 }}>
                      {group.member_count} 人
                    </Typography.Text>
                  </a>
                ))}
                {(groups.data?.items ?? []).length === 0 ? (
                  <Typography.Text type="secondary">还没有课题组</Typography.Text>
                ) : null}
              </Space>
            </Card>
          </Space>
        </Col>
      </Row>
    </Page>
  )
}
