/**
 * 加载更多。
 *
 * **游标分页没有"第几页"**——后端只给一个不透明的游标，
 * 所以 UI 只能说"还有更多"，不能说"第 2 页"。
 */

import { Button, Space, Typography } from 'antd'
import { DownOutlined } from '@ant-design/icons'

interface LoadMoreProps {
  hasMore: boolean
  loading?: boolean
  /** 已加载条数 */
  count?: number
  /** 量词——"个"、"篇"、"条" */
  unit?: string
  onLoadMore: () => void
}

export function LoadMore({ hasMore, loading, count, unit = '条', onLoadMore }: LoadMoreProps) {
  if (!hasMore) {
    return count ? (
      <div className="load-more">
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          已显示全部 {count} {unit}
        </Typography.Text>
      </div>
    ) : null
  }
  return (
    <div className="load-more">
      <Space>
        {count !== undefined ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            已加载 {count} {unit}
          </Typography.Text>
        ) : null}
        <Button size="small" loading={loading} icon={<DownOutlined />} onClick={onLoadMore}>
          加载更多
        </Button>
      </Space>
    </div>
  )
}
