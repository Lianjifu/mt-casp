/**
 * 状态色板与中文名。
 *
 * **与后端枚举一一对应**——新增状态时两边一起改，
 * 不允许前端自造状态名或只靠颜色区分（配图标与文字，无障碍要求）。
 */

import type { ActorType, ArtifactKind, BatchStatus, FailureCategory, JobStatus } from '@/types'

type TagColor = 'default' | 'processing' | 'success' | 'warning' | 'error' | 'purple'

interface StatusMeta {
  label: string
  color: TagColor
  /** 活跃状态在列表里带脉冲动画。 */
  pulsing?: boolean
}

export const JOB_STATUS_META: Record<JobStatus, StatusMeta> = {
  CREATED: { label: '已创建', color: 'default' },
  VALIDATING: { label: '校验中', color: 'default' },
  QUEUED: { label: '排队中', color: 'processing' },
  DISPATCHING: { label: '派发中', color: 'processing' },
  SUBMITTED: { label: '已提交', color: 'processing' },
  RUNNING: { label: '运行中', color: 'success', pulsing: true },
  COLLECTING: { label: '收集中', color: 'processing' },
  SUCCEEDED: { label: '成功', color: 'success' },
  FAILED: { label: '失败', color: 'error' },
  CANCELLED: { label: '已取消', color: 'warning' },
  REJECTED: { label: '已拒绝', color: 'warning' },
  RETRY_WAIT: { label: '等待重试', color: 'purple' },
  CANCELLING: { label: '取消中', color: 'warning' },
}

/** 交互式会话状态。RUNNING 带脉冲——节点活着就该看得出。 */
export const SESSION_STATUS_META: Record<string, StatusMeta> = {
  PENDING: { label: '分配中', color: 'processing' },
  RUNNING: { label: '运行中', color: 'success', pulsing: true },
  EXPIRED: { label: '已过期', color: 'default' },
  RELEASED: { label: '已释放', color: 'default' },
  FAILED: { label: '分配失败', color: 'error' },
}

/** 工作流运行状态（与后端 `WorkflowRunStatus` 一致）。 */
export const WORKFLOW_STATUS_META: Record<string, StatusMeta> = {
  RUNNING: { label: '运行中', color: 'processing', pulsing: true },
  DONE: { label: '已完成', color: 'success' },
  FAILED: { label: '失败', color: 'error' },
  CANCELLED: { label: '已取消', color: 'warning' },
}

/**
 * 工作流步骤状态。
 *
 * **步骤状态与作业状态是两套枚举**——作业状态标签不能直接套，
 * 否则会出现"PENDING"这种没翻译的英文。
 */
export const STEP_STATUS_META: Record<string, StatusMeta> = {
  PENDING: { label: '等待上游', color: 'default' },
  RUNNING: { label: '运行中', color: 'processing', pulsing: true },
  SUBMITTED: { label: '已提交', color: 'processing' },
  SUCCEEDED: { label: '已完成', color: 'success' },
  FAILED: { label: '失败', color: 'error' },
  CANCELLED: { label: '已取消', color: 'warning' },
}

export const BATCH_STATUS_META: Record<BatchStatus, StatusMeta> = {
  CREATING: { label: '生成中', color: 'processing' },
  RUNNING: { label: '运行中', color: 'processing', pulsing: true },
  DONE: { label: '已完成', color: 'success' },
  FAILED: { label: '失败', color: 'error' },
  CANCELLED: { label: '已取消', color: 'warning' },
}

export const ARTIFACT_KIND_LABEL: Record<ArtifactKind, string> = {
  INPUT: '输入文件',
  OUTPUT: '结果文件',
  LOG: '日志',
  CHECKPOINT: '检查点',
  RESULT_SUMMARY: '结果摘要',
}

/** 保留策略分级（与后端 `RetentionClass` 一致）。 */
export const RETENTION_CLASS_LABEL: Record<string, string> = {
  PERMANENT: '永久保留',
  STANDARD: '标准保留',
  EPHEMERAL: '临时保留',
}

export const ACTOR_LABEL: Record<ActorType, string> = {
  USER: '用户',
  SYSTEM: '系统',
  EXECUTOR: '集群执行代理',
  SCHEDULER: '调度器',
}

export const FAILURE_CATEGORY_LABEL: Record<FailureCategory, string> = {
  INPUT_ERROR: '输入错误',
  PARAM_ERROR: '参数错误',
  RUNTIME_ERROR: '运行错误',
  OOM: '内存不足',
  NOT_CONVERGED: '结果未收敛',
  NODE_FAILURE: '节点故障',
  TIMEOUT: '超时',
  CANCELLED: '已取消',
  NETWORK: '网络故障',
  ARCHIVE: '归档失败',
  PARSE: '解析失败',
  UNKNOWN: '未知',
}

/** 保留策略兜底——后端加了新等级时前端不至于渲染空白。 */
export function retentionClassLabel(value: string): string {
  return RETENTION_CLASS_LABEL[value] ?? value
}

/** 未知状态兜底——后端加了新状态时前端不至于渲染空白。 */
export function jobStatusMeta(status: string): StatusMeta {
  return JOB_STATUS_META[status as JobStatus] ?? { label: status, color: 'default' }
}

/** 会话状态兜底——后端加了新状态时前端不至于渲染空白。 */
export function sessionStatusMeta(status: string): StatusMeta {
  return SESSION_STATUS_META[status] ?? { label: status, color: 'default' }
}

/** 工作流状态兜底。 */
export function workflowStatusMeta(status: string): StatusMeta {
  return WORKFLOW_STATUS_META[status] ?? { label: status, color: 'default' }
}

/** 步骤状态兜底。 */
export function stepStatusMeta(status: string): StatusMeta {
  return STEP_STATUS_META[status] ?? { label: status, color: 'default' }
}

export function batchStatusMeta(status: string): StatusMeta {
  return BATCH_STATUS_META[status as BatchStatus] ?? { label: status, color: 'default' }
}

export function failureCategoryLabel(category: string): string {
  return FAILURE_CATEGORY_LABEL[category as FailureCategory] ?? category
}
