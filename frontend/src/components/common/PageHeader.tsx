/** 页头：标题 + 描述 + 右侧操作区。 */

import { Typography } from 'antd'
import type { ReactNode } from 'react'

interface PageHeaderProps {
  title: ReactNode
  description?: ReactNode
  extra?: ReactNode
  /** 标题下方的分隔线——有操作区时更清楚 */
  divider?: boolean
}

export function PageHeader({ title, description, extra, divider }: PageHeaderProps) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'space-between',
        gap: 16,
        marginBottom: divider ? 16 : 20,
        flexWrap: 'wrap',
      }}
    >
      <div style={{ minWidth: 0 }}>
        <Typography.Title level={4} className="page-title">
          {title}
        </Typography.Title>
        {description ? (
          <div className="page-subtitle" style={{ marginTop: 4 }}>
            {description}
          </div>
        ) : null}
      </div>
      {extra ? <div style={{ flexShrink: 0 }}>{extra}</div> : null}
    </div>
  )
}
