/**
 * 列表行内的作业操作。
 *
 * **取消与重试直接放在行里**——用户看到失败的作业就想立刻重试，
 * 让他先点进详情再找按钮是多绕一圈。
 *
 * **取消是后端说了算**——点了先发请求，后端确认后才算取消；
 * 前端不假装状态已经变了。
 */

import { ReloadOutlined, StopOutlined } from '@ant-design/icons'
import { App, Button, Popconfirm, Space } from 'antd'

import type { JobResponse } from '@/api/common'
import { useCancelAnyJob, useRetryAnyJob } from '@/api/jobs'
import { useAuthStore } from '@/store/auth'

/** 终态之外的任务才需要取消。 */
const CANCELLABLE = ['CREATED', 'VALIDATING', 'QUEUED', 'DISPATCHING', 'SUBMITTED', 'RUNNING']
const RETRYABLE = ['FAILED', 'CANCELLED', 'REJECTED']

export function JobRowActions({
  job,
  onDone,
}: {
  job: JobResponse
  /** 操作完成后通知外层刷新列表 */
  onDone?: () => void
}) {
  const { message } = App.useApp()
  const capabilities = useAuthStore((state) => state.capabilities)
  const cancel = useCancelAnyJob()
  const retry = useRetryAnyJob()

  const canCancel = capabilities.includes('job.cancel') && CANCELLABLE.includes(job.status)
  const canRetry = capabilities.includes('job.retry') && RETRYABLE.includes(job.status)

  if (!canCancel && !canRetry) {
    return null
  }

  return (
    <Space size={4}>
      {canCancel ? (
        <Popconfirm
          title="取消这个作业？"
          description="已派发的作业会先下发取消命令，底层作业终止后才落终态。"
          okText="取消作业"
          okButtonProps={{ danger: true }}
          cancelText="再想想"
          onConfirm={() =>
            cancel.mutate(job.id, {
              onSuccess: () => {
                message.success('已提交取消请求')
                onDone?.()
              },
              onError: (error) =>
                message.error(error instanceof Error ? error.message : '取消失败'),
            })
          }
        >
          <Button type="link" size="small" icon={<StopOutlined />} loading={cancel.isPending}>
            取消
          </Button>
        </Popconfirm>
      ) : null}
      {canRetry ? (
        <Popconfirm
          title="重试这个作业？"
          description="会创建一次新的执行尝试，历史尝试保留。"
          okText="重试"
          cancelText="取消"
          onConfirm={() =>
            retry.mutate(job.id, {
              onSuccess: () => {
                message.success('已发起重试')
                onDone?.()
              },
              onError: (error) =>
                message.error(error instanceof Error ? error.message : '重试失败'),
            })
          }
        >
          <Button type="link" size="small" icon={<ReloadOutlined />} loading={retry.isPending}>
            重试
          </Button>
        </Popconfirm>
      ) : null}
    </Space>
  )
}
