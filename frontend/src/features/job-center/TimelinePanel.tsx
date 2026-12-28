/**
 * 状态时间线。
 *
 * **事件流是只追加的**——时间线直接渲染后端给的事件，
 * 不在前端推断状态变化。
 *
 * **状态名用中文**——事件里记的是枚举值（`QUEUED`），
 * 直接显示出来用户得自己翻译。
 */

import { Card, Empty, Timeline, Typography } from 'antd'

import { StatusTag } from '@/components/common/StatusTag'
import { useJobEvents } from '@/api/jobs'
import { ACTOR_LABEL, jobStatusMeta } from '@/constants/status'
import type { ActorType } from '@/types'

function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒`
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`
  return `${(seconds / 3600).toFixed(1)} 小时`
}

export function TimelinePanel({ jobId }: { jobId: string }) {
  const events = useJobEvents(jobId)
  const items = events.data ?? []

  if (items.length === 0) {
    return (
      <Card className="app-card">
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有状态迁移记录" />
      </Card>
    )
  }

  return (
    <Card className="app-card">
      <Timeline
        items={items.map((event, index) => {
          const previous = index > 0 ? items[index - 1] : null
          const gap =
            previous && event.created_at && previous.created_at
              ? Math.round(
                  (new Date(event.created_at).getTime() -
                    new Date(previous.created_at).getTime()) /
                    1000,
                )
              : null
          const failed = event.to_status === 'FAILED'
          return {
            color: failed ? 'red' : 'blue',
            children: (
              <div className="job-event">
                <div className="job-event__head">
                  {event.from_status ? (
                    <>
                      <span className="job-event__from">
                        {jobStatusMeta(event.from_status).label}
                      </span>
                      <span className="job-event__arrow">→</span>
                    </>
                  ) : null}
                  <StatusTag status={event.to_status} />
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {ACTOR_LABEL[event.actor_type as ActorType] ?? event.actor_type}
                  </Typography.Text>
                  {gap !== null && gap >= 0 ? (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      耗时 {formatDuration(gap)}
                    </Typography.Text>
                  ) : null}
                </div>
                {event.message ? <div className="job-event__message">{event.message}</div> : null}
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {event.created_at ? new Date(event.created_at).toLocaleString('zh-CN') : ''}
                </Typography.Text>
                {failed && event.payload && Object.keys(event.payload).length > 0 ? (
                  <pre className="job-event__payload">{JSON.stringify(event.payload, null, 2)}</pre>
                ) : null}
              </div>
            ),
          }
        })}
      />
    </Card>
  )
}
