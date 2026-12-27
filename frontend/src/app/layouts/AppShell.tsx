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
import type { ReactNode } from 'react'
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
   * 按能力过滤后的分组。
   *
   * **一个条目都不剩的分组整个丢掉**——留个空标题在那里，
   * 用户会以为下面有东西没显示出来。
   */
  const groups = menu
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) => !item.capability || capabilities.includes(item.capability),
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

  /** 切租户后清空查询缓存——避免上一个租户的数据串台。 */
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
        collapsible
        collapsed={collapsed}
        trigger={null}
        width={228}
        style={{
          background: 'var(--surface-raised)',
          borderRight: '1px solid var(--border-subtle)',
          position: 'sticky',
          top: 0,
          height: '100vh',
          // 侧栏改成纵向 flex——菜单区自己滚，底部的主题切换固定在左下角。
          display: 'flex',
          flexDirection: 'column',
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
         * **平台管理员同时有门户和管理后台两套菜单**——进了后台，
         * 侧栏整棵树换掉，用户就没有路回去了。切换器摆在菜单正上方，
         * 让"我在哪、怎么去另一边"始终可见。
         */}
        {isPlatformAdmin ? (
          <div style={{ padding: '10px 12px 2px' }}>
            {collapsed ? (
              <Tooltip title={workspace === 'admin' ? '回到算力门户' : '进入管理后台'}>
                <Button
                  type="text"
                  aria-label="切换工作区"
                  icon={<SwapOutlined />}
                  onClick={() => navigate(workspace === 'admin' ? '/' : '/admin/tenants')}
                />
              </Tooltip>
            ) : (
              <Segmented
                block
                size="small"
                value={workspace}
                onChange={(value) =>
                  navigate(value === 'admin' ? '/admin/tenants' : '/')
                }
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
         * 主题切换固定在侧栏左下角。
         *
         * **不占顶栏**——顶栏右边是租户与账号这类高频操作，
         * 主题切换是低频偏好设置，压在左下角不跟它们抢位置。
         */}
        <div
          style={{
            flexShrink: 0,
            borderTop: '1px solid var(--border-subtle)',
            padding: collapsed ? '8px 0' : '8px 12px',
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
                style={{ minWidth: 190 }}
                onChange={handleTenantChange}
                options={tenants.map((tenant) => ({
                  value: tenant.id,
                  label: `${tenant.name}（${tenant.role}）`,
                }))}
              />
            ) : null}
            <Dropdown menu={accountMenu} placement="bottomRight">
              <Space style={{ cursor: 'pointer' }} size={8}>
                <Avatar size={30} icon={<UserOutlined />} />
                <span>{user?.display_name ?? user?.email}</span>
              </Space>
            </Dropdown>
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
