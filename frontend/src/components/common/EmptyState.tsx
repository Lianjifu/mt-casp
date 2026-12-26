/**
 * 空态。
 *
 * **区分"没有数据"与"筛选没命中"**——后者要给"清除筛选"的出口，
 * 否则用户会以为系统里没有数据。
 */

import { Button, Empty } from 'antd'
import type { ReactNode } from 'react'

interface EmptyStateProps {
  description?: ReactNode
  /** 筛选无命中时为 true——会显示清除筛选按钮 */
  filtered?: boolean
  onClearFilters?: () => void
}

export function EmptyState({ description, filtered, onClearFilters }: EmptyStateProps) {
  return (
    <Empty
      description={description ?? (filtered ? '没有符合筛选条件的数据' : '暂无数据')}
      image={Empty.PRESENTED_IMAGE_SIMPLE}
    >
      {filtered && onClearFilters ? (
        <Button type="primary" ghost onClick={onClearFilters}>
          清除筛选
        </Button>
      ) : null}
    </Empty>
  )
}
