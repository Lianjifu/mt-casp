/**
 * 业务枚举与联合类型。
 *
 * **能力码来自后端 `/api/v1/auth/me` 下发的集合**，前端不自行推断权限规则；
 * 这里只是把后端的取值列出来，方便写类型与菜单过滤。
 */

/** 细粒度能力（与后端 `Capability` 一一对应）。 */
export const CAPABILITIES = [
  'tenant.manage',
  'group.manage',
  'project.read',
  'project.write',
  'project.manage_members',
  'job.read',
  'job.submit',
  'job.cancel',
  'job.retry',
  'batch.create',
  'file.read',
  'file.write',
  'quota.read',
  'usage.read',
  'template.read',
  'template.manage',
  'resource.read',
  'cluster.manage',
  'price.manage',
  'knowledge.read',
  'knowledge.write',
  'session.read',
  'session.write',
] as const

export type Capability = (typeof CAPABILITIES)[number]

/**
 * 租户角色。
 *
 * **与后端 `TenantRole` 一一对应**——后端认的是 `RESEARCHER` / `AUDITOR`，
 * 前端自造 `TENANT_RESEARCHER` 会让加成员、授权这类操作全部失败。
 */
export const TENANT_ROLES = ['TENANT_ADMIN', 'RESEARCHER', 'AUDITOR'] as const
export type TenantRole = (typeof TENANT_ROLES)[number]

/** 项目角色。与后端 `ProjectRole` 一一对应。 */
export const PROJECT_ROLES = ['PROJECT_ADMIN', 'RESEARCHER', 'VIEWER'] as const
export type ProjectRole = (typeof PROJECT_ROLES)[number]

/** 课题组角色。与后端 `GroupRole` 一一对应。 */
export const GROUP_ROLES = ['LEADER', 'MEMBER'] as const
export type GroupRole = (typeof GROUP_ROLES)[number]

/** 跨组共享的权限级别。与后端 `SharedPermission` 一一对应。 */
export const SHARED_PERMISSIONS = ['VIEW', 'WRITE'] as const
export type SharedPermission = (typeof SHARED_PERMISSIONS)[number]

/** 作业状态（与后端 `JobStatus` 一致）。 */
export const JOB_STATUSES = [
  'CREATED',
  'VALIDATING',
  'QUEUED',
  'DISPATCHING',
  'SUBMITTED',
  'RUNNING',
  'COLLECTING',
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
  'REJECTED',
  'RETRY_WAIT',
  'CANCELLING',
] as const
export type JobStatus = (typeof JOB_STATUSES)[number]

/** 终态——这些状态不再轮询。 */
export const TERMINAL_JOB_STATUSES: readonly JobStatus[] = [
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
  'REJECTED',
]

export function isTerminal(status: string): boolean {
  return (TERMINAL_JOB_STATUSES as readonly string[]).includes(status)
}

/** 产物类型。 */
export const ARTIFACT_KINDS = ['INPUT', 'OUTPUT', 'LOG', 'CHECKPOINT', 'RESULT_SUMMARY'] as const
export type ArtifactKind = (typeof ARTIFACT_KINDS)[number]

/** 触发方。 */
export const ACTOR_TYPES = ['USER', 'SYSTEM', 'EXECUTOR', 'SCHEDULER'] as const
export type ActorType = (typeof ACTOR_TYPES)[number]

/** 失败类别。 */
export const FAILURE_CATEGORIES = [
  'INPUT_ERROR',
  'PARAM_ERROR',
  'RUNTIME_ERROR',
  'OOM',
  'NOT_CONVERGED',
  'NODE_FAILURE',
  'TIMEOUT',
  'CANCELLED',
  'NETWORK',
  'ARCHIVE',
  'PARSE',
  'UNKNOWN',
] as const
export type FailureCategory = (typeof FAILURE_CATEGORIES)[number]

/** 批次状态。 */
export const BATCH_STATUSES = ['CREATING', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED'] as const
export type BatchStatus = (typeof BATCH_STATUSES)[number]

/** 保留策略。 */
export const RETENTION_CLASSES = ['PERMANENT', 'STANDARD', 'EPHEMERAL'] as const
export type RetentionClass = (typeof RETENTION_CLASSES)[number]
