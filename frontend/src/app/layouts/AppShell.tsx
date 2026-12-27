/**
 * 应用外壳：侧栏 + 顶栏 + 内容区。
 *
 * 门户与管理后台共用同一个壳，只是菜单不同——
 * 两套布局的差异只有菜单与标题栏右侧的动作区。
 *
 * **侧栏用亮色**——深色侧栏在长时间阅读表格时压迫感强，
 * SaaS 主流做法是亮色侧栏 + 品牌色点缀当前项。
 */

import { LogoutOutlined, MenuFoldOutlined, MenuUnfoldOutlined, UserOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Avatar, Button, Dropdown, Layout, Menu, Select, Space, Tooltip, Typography } from 'antd'
import type { ReactNode } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'

import { logout as logoutRequest } from '@/api/auth'
import { getRefreshToken } from '@/api/client'
import type { MenuItem } from '@/app/menus'
import { useAuthStore, useIsPlatformAdmin } from '@/store/auth'
import { useUiStore } from '@/store/ui'

const { Header, Sider, Content } = Layout

interface AppShellProps {
  title: string
  menu: MenuItem[]
  /** 顶栏右侧额外内容 */
  extra?: ReactNode
}

export function AppShell({ title, menu, extra }: AppShellProps) {
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const collapsed = useUiStore((state) => state.siderCollapsed)
  const toggleSider = useUiStore((state) => state.toggleSider)
  const capabilities = useAuthStore((state) => state.capabilities)
  const tenants = useAuthStore((state) => state.tenants)
  const currentTenantId = useAuthStore((state) => state.currentTenantId)
  const setCurrentTenant = useAuthStore((state) => state.setCurrentTenant)
  const logoutStore = useAuthStore((state) => state.logout)
  const user = useAuthStore((state) => state.user)
  const isPlatformAdmin = useIsPlatformAdmin()

  const visible = menu.filter((item) => !item.capability || capabilities.includes(item.capability))

  const selectedKey =
    visible
      .map((item) => item.path)
      .filter((path): path is string => Boolean(path))
      .filter((path) => location.pathname === path || location.pathname.startsWith(`${path}/`))
      .sort((a, b) => b.length - a.length)[0] ?? ''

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
          overflow: 'auto',
        }}
      >
        <div
          style={{
            height: 56,
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: collapsed ? '0 20px' : '0 20px',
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
        <Menu
          mode="inline"
          selectedKeys={selectedKey ? [selectedKey] : []}
          style={{ background: 'transparent', paddingTop: 8, borderInlineEnd: 'none' }}
          items={visible.map((item) => ({
            key: item.key,
            icon: item.icon,
            label: item.label,
            onClick: () => navigate(item.path ?? '/'),
          }))}
        />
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
