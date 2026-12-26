/**
 * 应用外壳：侧栏 + 顶栏 + 内容区。
 *
 * 门户与管理后台共用同一个壳，只是菜单不同——
 * 两套布局的差异只有菜单与标题栏右侧的动作区。
 */

import { LogoutOutlined, MenuFoldOutlined, MenuUnfoldOutlined, UserOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Avatar, Button, Dropdown, Layout, Menu, Select, Space, Typography } from 'antd'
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
    <Layout style={{ minHeight: '100vh' }}>
      <Sider collapsible collapsed={collapsed} trigger={null} width={220}>
        <div style={{ padding: '16px 20px', fontWeight: 600, fontSize: 16 }}>{title}</div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={selectedKey ? [selectedKey] : []}
          items={visible.map((item) => ({
            key: item.key,
            icon: item.icon,
            label: item.label,
            onClick: () => item.path && navigate(item.path),
          }))}
        />
      </Sider>
      <Layout>
        <Header
          style={{
            background: '#fff',
            padding: '0 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            borderBottom: '1px solid #f0f0f0',
          }}
        >
          <Space>
            <Button
              type="text"
              aria-label="折叠侧栏"
              icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
              onClick={toggleSider}
            />
            <Typography.Text strong>{title}</Typography.Text>
          </Space>
          <Space size="middle">
            {extra}
            {tenants.length > 0 ? (
              <Select
                value={currentTenantId ?? undefined}
                style={{ minWidth: 200 }}
                onChange={handleTenantChange}
                options={tenants.map((tenant) => ({
                  value: tenant.id,
                  label: `${tenant.name}（${tenant.role}）`,
                }))}
              />
            ) : null}
            <Dropdown menu={accountMenu} placement="bottomRight">
              <Space style={{ cursor: 'pointer' }}>
                <Avatar size="small" icon={<UserOutlined />} />
                <span>{user?.display_name ?? user?.email}</span>
              </Space>
            </Dropdown>
          </Space>
        </Header>
        <Content style={{ padding: 16, background: '#f5f5f5' }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}
