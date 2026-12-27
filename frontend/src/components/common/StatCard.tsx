/**
 * 统计卡。
 *
 * **数字是主角**——标签小而淡，数值大而准，
 * 辅助信息（趋势、说明）排在下面。
 */

import { ArrowDownOutlined, ArrowUpOutlined } from '@ant-design/icons'
import { Card, Space, Statistic, Typography } from 'antd'
import type { ReactNode } from 'react'

interface StatCardProps {
  title: string
  value: number | string
  /** 后缀——核时、个、条 */
  suffix?: string
  precision?: number
  /** 辅助说明 */
  hint?: ReactNode
  /** 变化量与方向——有就显示涨跌 */
  delta?: number
  /** 点击跳转 */
  onClick?: () => void
  /** 数值着色——失败数、异常数用 */
  valueStyle?: { color?: string }
  icon?: ReactNode
}

export function StatCard({
  title,
  value,
  suffix,
  precision,
  hint,
  delta,
  onClick,
  valueStyle,
  icon,
}: StatCardProps) {
  return (
    <Card
      size="small"
      className={`stat-card${onClick ? ' stat-card--interactive' : ''}`}
      onClick={onClick}
      styles={{ body: { padding: '16px 20px' } }}
    >
      <Space direction="vertical" size={2} style={{ width: '100%' }}>
        <Space size={6} style={{ width: '100%', justifyContent: 'space-between' }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {title}
          </Typography.Text>
          {icon}
        </Space>
        <Statistic
          value={value}
          suffix={suffix ? <span style={{ fontSize: 13 }}>{suffix}</span> : undefined}
          precision={precision}
          valueStyle={{ fontSize: 26, fontWeight: 600, ...valueStyle }}
        />
        {delta !== undefined ? (
          <Space size={4}>
            <Typography.Text
              style={{
                fontSize: 12,
                color: delta > 0 ? 'var(--success)' : delta < 0 ? 'var(--danger)' : undefined,
              }}
            >
              {delta > 0 ? <ArrowUpOutlined /> : delta < 0 ? <ArrowDownOutlined /> : null}
              {Math.abs(delta)}
            </Typography.Text>
            {hint ? (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {hint}
              </Typography.Text>
            ) : null}
          </Space>
        ) : hint ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {hint}
          </Typography.Text>
        ) : null}
      </Space>
    </Card>
  )
}
