/**
 * 应用外壳：侧栏 + 顶栏 + 内容区。
 *
 * 门户与管理后台共用同一个壳，只是菜单不同——
 * 两套布局的差异只有菜单与标题栏右侧的动作区。
 *
 * **侧栏用亮色**——深色侧栏在长时间阅读表格时压迫感强，
 * SaaS 主流做法是亮色侧栏 + 品牌色点缀当前项。
 */

import {
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  MoonOutlined,
  SunOutlined,
  SwapOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import {
  Avatar,
  Button,
  Dropdown,
  Layout,
  Menu,
  Segmented,
  Select,
  Space,
  Tooltip,
  Typography,
} from 'antd'
import { useState, type ReactNode } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'

import { logout as logoutRequest } from '@/api/auth'
import { getRefreshToken } from '@/api/client'
import type { MenuGroup } from '@/app/menus'
import { useAuthStore, useIsPlatformAdmin } from '@/store/auth'
import { resolveTheme, useUiStore } from '@/store/ui'

const { Header, Sider, Content } = Layout

/** 平台管理员有两套菜单——门户和管理后台，得能来回切。 */
export type Workspace = 'portal' | 'admin'

interface AppShellProps {
  title: string
  menu: MenuGroup[]
  /** 当前所在的工作区 */
  workspace: Workspace
  /** 顶栏右侧额外内容 */
  extra?: ReactNode
}

export function AppShell({ title, menu, workspace, extra }: AppShellProps) {
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const collapsed = useUiStore((state) => state.siderCollapsed)
  const toggleSider = useUiStore((state) => state.toggleSider)
  // 窄屏自动收起侧栏。**与用户手动折叠分开存**——
  // 屏幕变窄不该改掉用户自己的偏好
  const [narrow, setNarrow] = useState(false)
  const themeMode = useUiStore((state) => state.themeMode)
  const systemDark = useUiStore((state) => state.systemDark)
  const toggleTheme = useUiStore((state) => state.toggleTheme)
  const capabilities = useAuthStore((state) => state.capabilities)
  const tenants = useAuthStore((state) => state.tenants)
  const currentTenantId = useAuthStore((state) => state.currentTenantId)
  const setCurrentTenant = useAuthStore((state) => state.setCurrentTenant)
  const logoutStore = useAuthStore((state) => state.logout)
  const user = useAuthStore((state) => state.user)
  const isPlatformAdmin = useIsPlatformAdmin()

  const isDark = resolveTheme(themeMode, systemDark) === 'dark'

  /**
   * 能不能在管理后台里找到页面。
   *
   * **平台管理员有全部平台级页面**；**租户管理员有"组织与权限"那一组**
   * （课题组、权限管理）。两者看到的侧栏内容不同，但都得能进来。
   */
  const canAccessAdmin =
    isPlatformAdmin || capabilities.includes('group.manage')

  /**
   * 按能力过滤后的分组。
   *
   * **一个条目都不剩的分组整个丢掉**——留个空标题在那里，
   * 用户会以为下面有东西没显示出来。
   */
  const groups = menu
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) =>
          (!item.capability || capabilities.includes(item.capability)) &&
          // **平台级条目只有平台管理员看得见**——管理后台里
          // 混着租户级页面（课题组、权限管理），租户管理员进来时
          // 不能看到点进去就 403 的入口。
          (!item.platformOnly || isPlatformAdmin),
      ),
    }))
    .filter((group) => group.items.length > 0)

  /**
   * 当前选中项的 **key**。
   *
   * **要的是 key 不是 path**——``Menu`` 的 ``selectedKeys`` 按 key 匹配，
   * 传 path 进去永远选不中，当前页在侧栏里就不会高亮。
   * 路径最长优先：``/projects`` 与 ``/projects/:id`` 都命中时取后者。
   */
  const selectedKey =
    groups
      .flatMap((group) => group.items)
      .filter(
        (item) =>
          item.path &&
          (location.pathname === item.path ||
            location.pathname.startsWith(`${item.path}/`)),
      )
      .sort((a, b) => (b.path?.length ?? 0) - (a.path?.length ?? 0))[0]?.key ?? ''

  /**
   * 切租户后清空查询缓存——避免上一个租户的数据串台。
   */
  function handleTenantChange(tenantId: string) {
    setCurrentTenant(tenantId)
    queryClient.clear()
    navigate('/')
  }

  async function handleLogout() {
    try {
      await logoutRequest(getRefreshToken())
    } catch {
      // 登出失败不阻塞本地登出——本地状态清掉即可
    }
    logoutStore()
    queryClient.clear()
    navigate('/login')
  }

  const accountMenu = {
    items: [
      { key: 'profile', label: user?.email ?? '', disabled: true },
      { type: 'divider' as const },
      { key: 'password', label: '修改密码', icon: <UserOutlined /> },
      ...(isPlatformAdmin
        ? [{ key: 'settings', label: '平台设置', icon: <UserOutlined /> }]
        : []),
      { type: 'divider' as const },
      { key: 'logout', label: '退出登录', icon: <LogoutOutlined />, danger: true },
    ],
    onClick: ({ key }: { key: string }) => {
      if (key === 'password') {
        navigate('/change-password')
      } else if (key === 'settings') {
        navigate('/admin/settings')
      } else if (key === 'logout') {
        void handleLogout()
      }
    },
  }

  return (
    <Layout style={{ minHeight: '100vh', background: 'var(--surface-canvas)' }}>
      <Sider
        className="app-sider"
        collapsible
        collapsed={collapsed || narrow}
        trigger={null}
        width={228}
        // **窄屏自动收起来**——侧栏固定 228px 的话，
        // 手机上内容区只剩两百来像素，表格与统计卡全被挤成竖排
        breakpoint="lg"
        onBreakpoint={(broken) => setNarrow(broken)}
        style={{
          background: 'var(--surface-raised)',
          borderRight: '1px solid var(--border-subtle)',
          position: 'sticky',
          top: 0,
          height: '100vh',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            height: 56,
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '0 20px',
            borderBottom: '1px solid var(--border-subtle)',
          }}
        >
          <div
            style={{
              width: 26,
              height: 26,
              borderRadius: 7,
              background: 'linear-gradient(135deg, var(--brand-500), var(--brand-600))',
              display: 'grid',
              placeItems: 'center',
              color: '#fff',
              fontWeight: 700,
              fontSize: 13,
              flexShrink: 0,
            }}
          >
            M
          </div>
          {collapsed ? null : (
            <Typography.Text strong style={{ fontSize: 15, letterSpacing: '-0.01em' }}>
              {title}
            </Typography.Text>
          )}
        </div>

        {/*
         * 工作区切换。
         *
         * **进了后台，侧栏整棵树换掉，用户就没有路回去了**——
         * 切换器摆在菜单正上方，让"我在哪、怎么去另一边"始终可见。
         *
         * **谁能看到它**：能在管理后台找到页面的人。
         * 平台管理员有全部平台级页面；租户管理员有"组织与权限"那一组。
         * 两边都能进后台，但看到的内容不同。
         */}
        {canAccessAdmin ? (
          <div style={{ padding: '10px 12px 2px' }}>
            {collapsed ? (
              <Tooltip title={workspace === 'admin' ? '回到算力门户' : '进入管理后台'}>
                <Button
                  type="text"
                  aria-label="切换工作区"
                  icon={<SwapOutlined />}
                  onClick={() => navigate(workspace === 'admin' ? '/' : '/admin')}
                />
              </Tooltip>
            ) : (
              <Segmented
                block
                size="small"
                value={workspace}
                onChange={(value) => navigate(value === 'admin' ? '/admin' : '/')}
                options={[
                  { label: '算力门户', value: 'portal' },
                  { label: '管理后台', value: 'admin' },
                ]}
              />
            )}
          </div>
        ) : null}
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
          <Menu
            mode="inline"
            selectedKeys={selectedKey ? [selectedKey] : []}
            style={{ background: 'transparent', paddingTop: 8, borderInlineEnd: 'none' }}
            items={
              collapsed
                ? // **折叠时收成纯图标栏**——分组标题在折叠态会挤成一条竖排文字，
                  // 既难看又点不开，索性不分组。
                  groups.flatMap((group) =>
                    group.items.map((item) => ({
                      key: item.key,
                      icon: item.icon,
                      label: item.label,
                      onClick: () => navigate(item.path ?? '/'),
                    })),
                  )
                : groups.map((group) => ({
                    key: group.key,
                    type: 'group' as const,
                    label: <span className="menu-group-label">{group.label}</span>,
                    children: group.items.map((item) => ({
                      key: item.key,
                      icon: item.icon,
                      label: item.label,
                      onClick: () => navigate(item.path ?? '/'),
                    })),
                  }))
            }
          />
        </div>

        {/*
         * 侧栏底部：主题切换 + 账号菜单。
         *
         * **账号那一块贴着底边**——它是全局入口，
         * 放在最下面反而更像"脚"，而不是一条普通菜单项。
         */}
        <div
          style={{
            flexShrink: 0,
            marginTop: 'auto',
            borderTop: '1px solid var(--border-subtle)',
            padding: collapsed ? '8px 0' : '8px 12px 10px',
          }}
        >
          <Button
            type="text"
            block
            aria-label="切换主题"
            icon={isDark ? <SunOutlined /> : <MoonOutlined />}
            onClick={toggleTheme}
            style={{ justifyContent: collapsed ? 'center' : 'flex-start' }}
          >
            {collapsed ? null : (isDark ? '切换到亮色' : '切换到暗色')}
          </Button>

          <div
            style={{
              marginTop: 6,
              paddingTop: 6,
              borderTop: '1px solid var(--border-subtle)',
            }}
          >
            <Dropdown menu={accountMenu} placement="topRight">
              <div
                role="button"
                aria-label="账号菜单"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '4px 8px',
                  borderRadius: 8,
                  cursor: 'pointer',
                  justifyContent: collapsed ? 'center' : 'flex-start',
                  overflow: 'hidden',
                }}
              >
                <Avatar size={28} icon={<UserOutlined />} style={{ flexShrink: 0 }} />
                {collapsed ? null : (
                  <span
                    style={{
                      fontSize: 13,
                      color: 'var(--text-secondary)',
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    {user?.display_name ?? user?.email}
                  </span>
                )}
              </div>
            </Dropdown>
          </div>
        </div>
      </Sider>
      <Layout style={{ background: 'var(--surface-canvas)' }}>
        <Header
          style={{
            background: 'var(--surface-raised)',
            padding: '0 24px',
            height: 56,
            lineHeight: '56px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            borderBottom: '1px solid var(--border-subtle)',
            position: 'sticky',
            top: 0,
            zIndex: 20,
          }}
        >
          <Space size={12}>
            <Tooltip title={collapsed ? '展开侧栏' : '折叠侧栏'}>
              <Button
                type="text"
                aria-label="折叠侧栏"
                icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                onClick={toggleSider}
              />
            </Tooltip>
            {collapsed ? (
              <Typography.Text strong>{title}</Typography.Text>
            ) : null}
          </Space>
          <Space size={12}>
            {extra}
            {tenants.length > 0 ? (
              <Select
                value={currentTenantId ?? undefined}
                aria-label="切换租户"
                style={{ minWidth: 190 }}
                onChange={handleTenantChange}
                options={tenants.map((tenant) => ({
                  value: tenant.id,
                  label: `${tenant.name}（${tenant.role}）`,
                }))}
              />
            ) : null}
          </Space>
        </Header>
        <Content style={{ padding: '24px', background: 'var(--surface-canvas)' }}>
          <div className="page">
            <Outlet />
          </div>
        </Content>
      </Layout>
    </Layout>
  )
}
