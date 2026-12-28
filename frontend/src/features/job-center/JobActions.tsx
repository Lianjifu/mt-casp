/**
 * 作业操作：取消、重试、下载全部结果。
 *
 * **取消是乐观更新**——点了立刻把状态显示成取消中，
 * 失败再回滚并提示；重试则等后端确认。
 */

import { DownloadOutlined, ReloadOutlined, StopOutlined } from '@ant-design/icons'
import { App, Button, Popconfirm, Space } from 'antd'

import type { JobResponse } from '@/api/common'
import { fetchArtifacts, requestDownloadUrls } from '@/api/files'
import { useCancelJob, useRetryJob } from '@/api/jobs'
import { useAuthStore } from '@/store/auth'

/** 终态之外的作业才需要取消。 */
const CANCELLABLE = ['CREATED', 'VALIDATING', 'QUEUED', 'DISPATCHING', 'SUBMITTED', 'RUNNING']
const RETRYABLE = ['FAILED', 'CANCELLED', 'REJECTED']

export function JobActions({ job }: { job: JobResponse }) {
  const { message } = App.useApp()
  const capabilities = useAuthStore((state) => state.capabilities)
  const cancel = useCancelJob(job.id)
  const retry = useRetryJob(job.id)

  const canCancel = capabilities.includes('job.cancel') && CANCELLABLE.includes(job.status)
  const canRetry = capabilities.includes('job.retry') && RETRYABLE.includes(job.status)

  /** 批量下载该作业的全部产物——后端逐条校验权限，无权限的会被跳过。 */
  async function downloadAll() {
    try {
      const page = await fetchArtifacts({ job_id: job.id, limit: 200 })
      const downloadable = page.items.filter((item) => item.kind !== 'LOG')
      if (downloadable.length === 0) {
        message.info('没有可下载的产物')
        return
      }
      const result = await requestDownloadUrls(downloadable.map((item) => item.id))
      for (const ticket of result.items ?? []) {
        window.open(ticket.url, '_blank', 'noopener')
      }
      if ((result.skipped ?? []).length > 0) {
        message.warning(`${(result.skipped ?? []).length} 个产物没有访问权限，已跳过`)
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : '批量下载失败')
    }
  }

  return (
    <Space>
      {canCancel ? (
        <Popconfirm
          title="取消这个作业？"
          description="已派发的作业会先下发取消命令，底层作业终止后才落终态。"
          okText="取消作业"
          okButtonProps={{ danger: true }}
          cancelText="再想想"
          onConfirm={() =>
            cancel.mutate(undefined, {
              onSuccess: () => message.success('已提交取消请求'),
              onError: (error) =>
                message.error(error instanceof Error ? error.message : '取消失败'),
            })
          }
        >
          <Button icon={<StopOutlined />} loading={cancel.isPending}>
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
            retry.mutate(undefined, {
              onSuccess: () => message.success('已发起重试'),
              onError: (error) =>
                message.error(error instanceof Error ? error.message : '重试失败'),
            })
          }
        >
          <Button icon={<ReloadOutlined />} loading={retry.isPending}>
            重试
          </Button>
        </Popconfirm>
      ) : null}
      <Button icon={<DownloadOutlined />} onClick={() => void downloadAll()}>
        下载结果
      </Button>
    </Space>
  )
}
