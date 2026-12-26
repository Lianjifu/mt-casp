/**
 * 侧栏菜单。
 *
 * **菜单按能力集合过滤**——能力来自后端 `/auth/me`，
 * 前端不自己推断"哪个角色能看哪个页面"。
 */

import {
  AppstoreOutlined,
  AuditOutlined,
  CloudServerOutlined,
  DatabaseOutlined,
  DollarOutlined,
  FileSearchOutlined,
  FolderOutlined,
  HistoryOutlined,
  ProjectOutlined,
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
  children?: MenuItem[]
}

export const PORTAL_MENU: MenuItem[] = [
  { key: 'dashboard', label: '工作台', icon: <AppstoreOutlined />, path: '/' },
  { key: 'projects', label: '项目', icon: <FolderOutlined />, path: '/projects' },
  { key: 'catalog', label: '软件目录', icon: <DatabaseOutlined />, path: '/catalog' },
  { key: 'jobs', label: '任务中心', icon: <ThunderboltOutlined />, path: '/jobs' },
  { key: 'batches', label: '批量计算', icon: <ProjectOutlined />, path: '/batches' },
  { key: 'usage', label: '用量统计', icon: <DollarOutlined />, path: '/usage', capability: 'usage.read' },
  { key: 'files', label: '科研数据', icon: <FileSearchOutlined />, path: '/files', capability: 'file.read' },
  {
    key: 'groups',
    label: '课题组',
    icon: <TeamOutlined />,
    path: '/groups',
    capability: 'group.manage',
  },
]

export const ADMIN_MENU: MenuItem[] = [
  { key: 'admin-tenants', label: '租户管理', icon: <FolderOutlined />, path: '/admin/tenants' },
  {
    key: 'admin-clusters',
    label: '集群与资源池',
    icon: <CloudServerOutlined />,
    path: '/admin/clusters',
  },
  { key: 'admin-quotas', label: '配额', icon: <ProjectOutlined />, path: '/admin/quotas' },
  { key: 'admin-prices', label: '单价簿', icon: <DollarOutlined />, path: '/admin/price-books' },
  { key: 'admin-templates', label: '模板', icon: <DatabaseOutlined />, path: '/admin/templates' },
  { key: 'admin-audit', label: '审计日志', icon: <AuditOutlined />, path: '/admin/audit' },
]

/** 平台设置入口（不占侧栏，收在右上角账号菜单里）。 */
export const PLATFORM_SETTINGS = {
  key: 'platform-settings',
  label: '平台设置',
  icon: <HistoryOutlined />,
  path: '/admin/settings',
}
