/**
 * 作业阶段进度。
 *
 * **用户问的是"到哪一步了"**——状态标签只说"运行中"，
 * 进度条说的是"提交 → 排队 → 运行 → 收集 → 完成"走到第几格。
 *
 * **失败停在它失败的那一格**——用时间戳反推它走到过哪一步，
 * 不猜：跑过就是运行那格，没跑过就是排队那格。
 */

import { Steps } from 'antd'

import type { JobResponse } from '@/api/common'

const STAGES = ['已提交', '排队', '运行', '收集', '完成']

/** 状态 → 阶段序号。终态之外的作业都在这几格里。 */
const STAGE_OF_STATUS: Record<string, number> = {
  CREATED: 0,
  VALIDATING: 0,
  QUEUED: 1,
  DISPATCHING: 1,
  SUBMITTED: 1,
  RETRY_WAIT: 1,
  RUNNING: 2,
  COLLECTING: 3,
  SUCCEEDED: 4,
}

/** 反推作业走到过哪一格——**失败也要停在它失败的那格**。 */
function stageOf(job: JobResponse): number {
  const direct = STAGE_OF_STATUS[job.status]
  if (direct !== undefined) {
    return direct
  }
  // 失败 / 取消 / 被拒：看它走到过哪一步
  if (job.started_at) {
    return 2
  }
  if (job.queued_at) {
    return 1
  }
  return 0
}

export function JobStageProgress({ job }: { job: JobResponse }) {
  const current = stageOf(job)
  const failed = job.status === 'FAILED' || job.status === 'REJECTED'
  const cancelled = job.status === 'CANCELLED' || job.status === 'CANCELLING'
  const finished = job.status === 'SUCCEEDED'

  return (
    <Steps
      size="small"
      current={current}
      status={failed ? 'error' : finished ? 'finish' : 'process'}
      items={STAGES.map((title) => ({ title }))}
      className={cancelled ? 'job-steps--cancelled' : undefined}
    />
  )
}
