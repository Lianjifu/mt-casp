/**
 * 权限管理。
 *
 * **这一页要能管事，不只是查表**——上半是"每个人现在是什么身份、怎么改"，
 * 下半是"每个角色到底能干什么"。两半的数据都来自后端：
 * 后端按能力鉴权，角色只是能力的打包方式，权威在那头。
 *
 * **矩阵按业务域分列**——23 个能力平铺一片没人读得下去，
 * 分成"组织与权限 / 算力与作业 / 数据与资源 / 用量与计费 / 平台运维"五列，
 * 一眼就知道一个角色管到哪一块。
 *
 * **能力是叠加的**——租户角色、课题组角色、项目角色、跨组共享四条路径取并集。
 * 所以"他为什么能提交作业"往往不是租户角色给的，是他在某个项目里是研究员。
 * 我的能力那一块把来源摊开，别让人以为能力只看一个地方。
 */

import { CheckCircleOutlined, LockOutlined, SafetyOutlined } from '@ant-design/icons'
import {
  Alert,
  App,
  Card,
  Col,
  Descriptions,
  Empty,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useMemo } from 'react'

import {
  usePermissionMatrix,
  usePermissionMembers,
  useUpdateMemberRole,
  type PermissionMatrixResponse,
  type PermissionMemberResponse,
} from '@/api/permissions'
import { useAuthStore } from '@/store/auth'
import { Page } from '@/components/common/Page'
import { StatCard } from '@/components/common/StatCard'

/** 租户角色 → 中文名与提示。 */
const TENANT_ROLE_META: Record<string, { label: string; hint: string }> = {
  TENANT_ADMIN: { label: '租户管理员', hint: '管课题组、配额、成员与全租户资源' },
  RESEARCHER: { label: '研究者', hint: '在项目里干活——具体能力由项目角色决定' },
  AUDITOR: { label: '审计员', hint: '只读，另加用量与配额查看' },
}

/**
 * 业务域 → 颜色。
 *
 * **一个域一套色**——扫矩阵时先按颜色分块，再看具体能力。
 */
const DOMAIN_COLOR: Record<string, string> = {
  组织与权限: 'purple',
  算力与作业: 'blue',
  数据与资源: 'green',
  用量与计费: 'gold',
  平台运维: 'volcano',
}

/** 域色（十六进制）——图标着色用；Tag 用的是 AntD 预设色名。 */
const DOMAIN_HEX: Record<string, string> = {
  组织与权限: '#722ed1',
  算力与作业: '#1677ff',
  数据与资源: '#52c41a',
  用量与计费: '#faad14',
  平台运维: '#fa541c',
}

export function PermissionsPage() {
  const { message } = App.useApp()
  const capabilities = useAuthStore((state) => state.capabilities)
  const user = useAuthStore((state) => state.user)
  const matrix = usePermissionMatrix()
  const members = usePermissionMembers()
  const updateRole = useUpdateMemberRole()

  const canManage = capabilities.includes('tenant.manage')
  /** 业务域——矩阵的列，也是能力清单与我的能力的分组顺序。 */
  const domains = useMemo(() => matrix.data?.domains ?? [], [matrix.data])

  /** 能力码 → 中文名。后端给的权威映射，前端不自己抄。 */
  const labelOf = useMemo(() => {
    const map = new Map<string, { label: string; domain: string }>()
    for (const item of matrix.data?.capabilities ?? []) {
      map.set(item.code, { label: item.label, domain: item.domain })
    }
    return map
  }, [matrix.data])

  const domainOf = useMemo(() => {
    const map = new Map<string, string>()
    for (const item of matrix.data?.capabilities ?? []) {
      map.set(item.code, item.domain)
    }
    return map
  }, [matrix.data])

  /** 我的能力按业务域分组。**分组顺序跟矩阵一致**——
   * 两处顺序不一样的话，读者得自己在脑子里对一次。 */
  const myCapabilityGroups = useMemo(() => {
    const groups = new Map<string, string[]>()
    for (const code of capabilities) {
      const domain = domainOf.get(code) ?? '其他'
      const list = groups.get(domain) ?? []
      list.push(labelOf.get(code)?.label ?? code)
      groups.set(domain, list)
    }
    return [...groups.entries()].sort(
      (a, b) => domains.indexOf(a[0]) - domains.indexOf(b[0]),
    )
  }, [capabilities, domainOf, labelOf, domains])

  const memberItems = useMemo(() => members.data ?? [], [members.data])

  /** 本租户有几个租户管理员——最后一个不能降级。 */
  const adminCount = useMemo(
    () => memberItems.filter((item) => item.tenant_role === 'TENANT_ADMIN').length,
    [memberItems],
  )

  const memberColumns: ColumnsType<PermissionMemberResponse> = [
    {
      title: '成员',
      dataIndex: 'display_name',
      key: 'display_name',
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{value}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {record.email}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: '租户角色',
      dataIndex: 'tenant_role',
      key: 'tenant_role',
      width: 180,
      render: (value: string, record) => {
        const meta = TENANT_ROLE_META[value]
        // **最后一个管理员不能降级**——租户不能没有管理员。
        // 别的角色随便改，包括改自己的（交接是正常需求）。
        const locked = value === 'TENANT_ADMIN' && adminCount <= 1
        if (!canManage || locked) {
          return (
            <Tooltip
              title={
                locked ? '本租户只剩一个租户管理员，不能降级' : (meta?.hint ?? '')
              }
            >
              <Tag color={value === 'TENANT_ADMIN' ? 'purple' : 'default'}>
                {meta?.label ?? value}
              </Tag>
            </Tooltip>
          )
        }
        return (
          <Select
            size="small"
            value={value}
            style={{ width: 140 }}
            loading={updateRole.isPending}
            onChange={(next) =>
              updateRole.mutate(
                { userId: record.user_id, payload: { tenant_role: next } },
                {
                  onSuccess: () => message.success(`${record.display_name} 的租户角色已改为 ${TENANT_ROLE_META[next]?.label ?? next}`),
                  onError: (error) =>
                    message.error(error instanceof Error ? error.message : '改角色失败'),
                },
              )
            }
            options={Object.entries(TENANT_ROLE_META).map(([key, meta]) => ({
              value: key,
              label: meta.label,
            }))}
          />
        )
      },
    },
    {
      title: '课题组身份',
      dataIndex: 'groups',
      key: 'groups',
      render: (value: PermissionMemberResponse['groups']) =>
        !value || value.length === 0 ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            —
          </Typography.Text>
        ) : (
          <Space size={4} wrap>
            {value.map((item) => (
              <Tag key={item.group_id}>{`${item.group_name} · ${item.role_label}`}</Tag>
            ))}
          </Space>
        ),
    },
    {
      title: '项目身份',
      dataIndex: 'projects',
      key: 'projects',
      render: (value: PermissionMemberResponse['projects']) =>
        !value || value.length === 0 ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            —
          </Typography.Text>
        ) : (
          <Space size={4} wrap>
            {value.map((item) => (
              <Tag key={item.project_id} color="blue">{`${item.project_name} · ${item.role_label}`}</Tag>
            ))}
          </Space>
        ),
    },
  ]

  const matrixColumns: ColumnsType<PermissionMatrixResponse['roles'][number]> = [
      {
        title: '角色',
        dataIndex: 'role_label',
        key: 'role_label',
        width: 150,
        render: (value: string, record) => (
          <Space direction="vertical" size={0}>
            <Typography.Text strong>{value}</Typography.Text>
            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
              {record.scope_label} · {record.role}
            </Typography.Text>
          </Space>
        ),
      },
      ...domains.map((domain) => ({
        title: domain,
        dataIndex: domain,
        key: domain,
        align: 'center' as const,
        render: (_value: unknown, record: PermissionMatrixResponse['roles'][number]) => {
          const codes = record.capabilities.filter((code) => domainOf.get(code) === domain)
          if (codes.length === 0) {
            return (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                —
              </Typography.Text>
            )
          }
          return (
            <Tooltip
              title={
                <Space direction="vertical" size={2}>
                  {codes.map((code) => (
                    <span key={code}>{labelOf.get(code)?.label ?? code}</span>
                  ))}
                </Space>
              }
            >
              <CheckCircleOutlined style={{ color: DOMAIN_HEX[domain], fontSize: 16 }} />
            </Tooltip>
          )
        },
      })),
      {
        title: '能力数',
        dataIndex: 'capabilities',
        key: 'capabilities',
        width: 80,
        align: 'center' as const,
        render: (value: string[]) => <span className="tabular">{value.length}</span>,
      },
    ]

  return (
    <Page
      title="权限管理"
      description="角色是能力的打包方式，后端按能力鉴权。这里能看矩阵，也能改成员在租户内的角色。"
    >
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} lg={6}>
          <StatCard
            title="能力"
            value={matrix.data?.capabilities.length ?? 0}
            suffix="项"
            hint="平台定义的能力码"
            icon={<LockOutlined style={{ color: 'var(--text-tertiary)' }} />}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="角色"
            value={matrix.data?.roles.length ?? 0}
            suffix="个"
            hint="租户级 / 项目级 / 组级 / 共享"
            icon={<SafetyOutlined style={{ color: 'var(--text-tertiary)' }} />}
          />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard title="本租户成员" value={memberItems.length} suffix="人" />
        </Col>
        <Col xs={12} lg={6}>
          <StatCard
            title="我拥有"
            value={capabilities.length}
            suffix="项"
            hint={user?.is_platform_admin ? '平台管理员：默认全部能力' : '按四条身份路径叠加'}
          />
        </Col>
      </Row>

      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Card
          title="成员与角色"
          size="small"
          className="app-card"
          extra={
            canManage ? (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                租户管理员可改租户角色
              </Typography.Text>
            ) : (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                只有租户管理员能改角色
              </Typography.Text>
            )
          }
        >
          {canManage ? (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="能力是叠加的"
              description="租户角色只给底子，一个人到底能干什么，还要看他所在的课题组与项目。"
            />
          ) : null}
          <Table
            size="small"
            className="app-table"
            rowKey="user_id"
            loading={members.isLoading}
            columns={memberColumns}
            dataSource={memberItems}
            pagination={false}
            locale={{
              emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本租户还没有成员" />,
            }}
          />
        </Card>

        <Card title="角色与能力" size="small" className="app-card">
          <Table
            size="small"
            className="app-table"
            rowKey={(record) => `${record.scope}-${record.role}`}
            loading={matrix.isLoading}
            columns={matrixColumns}
            dataSource={matrix.data?.roles ?? []}
            pagination={false}
            scroll={{ x: 'max-content' }}
          />
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 12, marginBottom: 0 }}>
            能力解析顺序：
            {(matrix.data?.resolution_order ?? []).map((item, index) => (
              <span key={item}>
                {index > 0 ? ' → ' : ''}
                {item}
              </span>
            ))}
            。命中任一条即并入，不缓存——每次访问重新求值，撤权立即生效。
          </Typography.Paragraph>
        </Card>

        <Card title="能力清单" size="small" className="app-card">
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            每个能力的中文名、码与含义。矩阵里的勾对应这里的一条。
          </Typography.Paragraph>
          <div className="perm-list">
            {domains.map((domain) => {
              const items = (matrix.data?.capabilities ?? []).filter(
                (item) => item.domain === domain,
              )
              if (items.length === 0) {
                return null
              }
              return (
                <div key={domain} className="perm-list__group">
                  <div className="perm-list__head">
                    <span
                      className="perm-list__dot"
                      style={{ background: DOMAIN_HEX[domain] }}
                    />
                    {domain}
                  </div>
                  <div className="perm-list__items">
                    {items.map((item) => (
                      <Tooltip key={item.code} title={item.description}>
                        <div className="perm-list__item">
                          <span className="perm-list__label">{item.label}</span>
                          <code className="perm-list__code">{item.code}</code>
                        </div>
                      </Tooltip>
                    ))}
                  </div>
                </div>
              )
            })}
          </div>
        </Card>

        <Card title="我当前的能力" size="small" className="app-card">
          {capabilities.length === 0 ? (
            <Typography.Text type="secondary">没有任何能力</Typography.Text>
          ) : (
            <Space direction="vertical" size="middle" style={{ width: '100%' }}>
              {myCapabilityGroups.map(([domain, labels]) => (
                <div key={domain}>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {domain}
                  </Typography.Text>
                  <div style={{ marginTop: 4 }}>
                    <Space size={4} wrap>
                      {labels.map((label) => (
                        <Tag key={label} color={DOMAIN_COLOR[domain]}>
                          {label}
                        </Tag>
                      ))}
                    </Space>
                  </div>
                </div>
              ))}
              <Descriptions size="small" column={1} bordered>
                <Descriptions.Item label="平台身份">
                  {user?.is_platform_admin ? '平台管理员' : '租户成员'}
                </Descriptions.Item>
                <Descriptions.Item label="说明">
                  能力来自四条路径的并集——租户角色、课题组角色、项目角色与跨组共享。
                  在「成员与角色」里能看清自己持有哪些身份。
                </Descriptions.Item>
              </Descriptions>
            </Space>
          )}
        </Card>
      </Space>
    </Page>
  )
}
