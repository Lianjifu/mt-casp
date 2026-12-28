/**
 * 页面骨架。
 *
 * **统一页面的结构**——页头、筛选条、内容区。
 * 各页只填内容，骨架与间距由这里保证一致。
 */

import { Card, Space } from 'antd'
import type { ReactNode } from 'react'

interface PageProps {
  title: ReactNode
  description?: ReactNode
  /** 页头右侧的操作区 */
  actions?: ReactNode
  /** 筛选条 */
  filters?: ReactNode
  children?: ReactNode
  /** 去掉内容区的卡片外壳——页面自己要排版时用 */
  bare?: boolean
}

export function Page({ title, description, actions, filters, children, bare }: PageProps) {
  return (
    <div>
      <PageHeaderBlock title={title} description={description} actions={actions} />
      {filters ? (
        <div className="filter-bar">
          <Space wrap size={10}>
            {filters}
          </Space>
        </div>
      ) : null}
      {bare ? children : <Card className="app-card">{children}</Card>}
    </div>
  )
}

/** 页头——与 `PageHeader` 同一套样式，但不带卡片外壳。 */
export function PageHeaderBlock({
  title,
  description,
  actions,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
}) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'space-between',
        gap: 16,
        marginBottom: filtersGap,
        flexWrap: 'wrap',
      }}
    >
      <div style={{ minWidth: 0 }}>
        <h1 className="page-title" style={{ margin: 0 }}>
          {title}
        </h1>
        {description ? (
          <div className="page-subtitle" style={{ marginTop: 4 }}>
            {description}
          </div>
        ) : null}
      </div>
      {actions ? (
        // **操作区要能换行**——窄屏上四五个按钮挤在一行会顶出屏幕，
        // flexShrink: 0 只让它溢出，不让它换行
        <div style={{ flexShrink: 0, maxWidth: '100%' }}>{actions}</div>
      ) : null}
    </div>
  )
}

const filtersGap = 20
