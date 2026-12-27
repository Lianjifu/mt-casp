/**
 * 侧栏菜单。
 *
 * **菜单按能力集合过滤**——能力来自后端 `/auth/me`，
 * 前端不自己推断"哪个角色能看哪个页面"。
 *
 * **分组而不是平铺**——十来个页面平铺一列，分组标题才看得出
 * "这是概览、这是算力、这是资源"。分组只是导航的组织方式，
 * 不改变权限判定——过滤后一个条目都不剩的分组整个不显示。
 */

import {
  ApartmentOutlined,
  AppstoreOutlined,
  AuditOutlined,
  CloudServerOutlined,
  ClusterOutlined,
  DatabaseOutlined,
  DollarOutlined,
  FileSearchOutlined,
  FolderOutlined,
  HistoryOutlined,
  NodeIndexOutlined,
  ProjectOutlined,
  SafetyOutlined,
  TeamOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import type { ReactNode } from 'react'

import type { Capability } from '@/types'

export interface MenuItem {
  key: string
  label: string
  icon?: ReactNode
  path?: string
  /** 需要的能力；不填表示登录即可见 */
  capability?: Capability
}

export interface MenuGroup {
  key: string
  /** 分组标题 */
  label: string
  items: MenuItem[]
}

export const PORTAL_MENU: MenuGroup[] = [
  {
    key: 'g-overview',
    label: '概览',
    items: [{ key: 'dashboard', label: '工作台', icon: <AppstoreOutlined />, path: '/' }],
  },
  {
    key: 'g-compute',
    label: '算力与作业',
    items: [
      { key: 'jobs', label: '作业管理', icon: <ThunderboltOutlined />, path: '/jobs' },
      { key: 'batches', label: '批量计算', icon: <ProjectOutlined />, path: '/batches' },
      { key: 'workflows', label: '工作流引擎', icon: <NodeIndexOutlined />, path: '/workflows' },
    ],
  },
  {
    key: 'g-resource',
    label: '资源与数据',
    items: [
      { key: 'projects', label: '项目管理', icon: <FolderOutlined />, path: '/projects' },
      { key: 'catalog', label: '软件管理', icon: <DatabaseOutlined />, path: '/catalog' },
      { key: 'files', label: '数据管理', icon: <FileSearchOutlined />, path: '/files', capability: 'file.read' },
    ],
  },
  {
    key: 'g-cost',
    label: '用量与成本',
    items: [
      {
        key: 'usage',
        label: '用量统计',
        icon: <DollarOutlined />,
        path: '/usage',
        capability: 'usage.read',
      },
    ],
  },
  {
    key: 'g-org',
    label: '组织与权限',
    items: [
      {
        key: 'groups',
        label: '课题组',
        icon: <TeamOutlined />,
        path: '/groups',
        capability: 'group.manage',
      },
      {
        key: 'permissions',
        label: '权限管理',
        icon: <SafetyOutlined />,
        path: '/permissions',
        capability: 'group.manage',
      },
    ],
  },
]

export const ADMIN_MENU: MenuGroup[] = [
  {
    key: 'g-access',
    label: '平台接入',
    items: [
      { key: 'admin-tenants', label: '租户管理', icon: <ApartmentOutlined />, path: '/admin/tenants' },
      {
        key: 'admin-clusters',
        label: '集群管理',
        icon: <CloudServerOutlined />,
        path: '/admin/clusters',
      },
      {
        key: 'admin-pools',
        label: '资源池管理',
        icon: <ClusterOutlined />,
        path: '/admin/resource-pools',
      },
    ],
  },
  {
    key: 'g-policy',
    label: '策略与计费',
    items: [
      { key: 'admin-quotas', label: '配额管理', icon: <ProjectOutlined />, path: '/admin/quotas' },
      { key: 'admin-prices', label: '单价簿', icon: <DollarOutlined />, path: '/admin/price-books' },
    ],
  },
  {
    key: 'g-content',
    label: '内容与审计',
    items: [
      {
        key: 'admin-templates',
        label: '模板管理',
        icon: <DatabaseOutlined />,
        path: '/admin/templates',
      },
      { key: 'admin-audit', label: '审计日志', icon: <AuditOutlined />, path: '/admin/audit' },
    ],
  },
]

/** 平台设置入口（不占侧栏，收在右上角账号菜单里）。 */
export const PLATFORM_SETTINGS = {
  key: 'platform-settings',
  label: '平台设置',
  icon: <HistoryOutlined />,
  path: '/admin/settings',
}
