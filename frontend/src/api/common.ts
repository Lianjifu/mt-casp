/** 接口层共享类型与查询键。 */

import type { Schemas } from './client'

export type Page<T> = {
  items: T[]
  next_cursor: string | null
}

/** 所有 Query key 都带租户前缀——切租户后不会串台。 */
export const queryKeys = {
  jobs: (params?: unknown) => ['jobs', params] as const,
  job: (id: string) => ['job', id] as const,
  jobEvents: (id: string) => ['job-events', id] as const,
  jobResults: (id: string) => ['job-results', id] as const,
  jobArtifacts: (id: string, kind?: string) => ['job-artifacts', id, kind ?? 'all'] as const,
  projects: () => ['projects'] as const,
  project: (id: string) => ['project', id] as const,
  projectMembers: (id: string) => ['project-members', id] as const,
  projectShares: (id: string) => ['project-shares', id] as const,
  applications: () => ['applications'] as const,
  applicationVersions: (id: string) => ['application-versions', id] as const,
  templates: (applicationId?: string) => ['templates', applicationId ?? 'all'] as const,
  template: (id: string) => ['template', id] as const,
  batches: (params?: unknown) => ['batches', params] as const,
  batch: (id: string) => ['batch', id] as const,
  batchJobs: (id: string) => ['batch-jobs', id] as const,
  batchSummary: (id: string) => ['batch-summary', id] as const,
  quotas: () => ['quotas'] as const,
  usage: (params?: unknown) => ['usage', params] as const,
  usageRecords: (params?: unknown) => ['usage-records', params] as const,
  usageCost: (params?: unknown) => ['usage-cost', params] as const,
  artifacts: (params?: unknown) => ['artifacts', params] as const,
  groups: () => ['groups'] as const,
  tenantUsers: () => ['tenant-users'] as const,
  receivedInvitations: () => ['received-invitations'] as const,
  tenantInvitations: () => ['tenant-invitations'] as const,
  projectQuota: (id: string) => ['project-quota', id] as const,
  group: (id: string) => ['group', id] as const,
  workflows: (params?: unknown) => ['workflows', params] as const,
  workflow: (id: string) => ['workflow', id] as const,
  adminTenants: () => ['admin-tenants'] as const,
  adminTenant: (id: string) => ['admin-tenant', id] as const,
  adminClusters: () => ['admin-clusters'] as const,
  adminPools: (clusterId: string) => ['admin-pools', clusterId] as const,
  adminResourcePools: () => ['admin-resource-pools'] as const,
  adminQuotas: (tenantId: string) => ['admin-quotas', tenantId] as const,
  adminPriceBooks: () => ['admin-price-books'] as const,
  adminAudit: (params?: unknown) => ['admin-audit', params] as const,
  adminUsers: (params?: unknown) => ['admin-users', params] as const,
  resourcePools: () => ['resource-pools'] as const,
  permissions: () => ['permissions'] as const,
  permissionMatrix: () => ['permission-matrix'] as const,
  permissionMembers: () => ['permission-members'] as const,
  knowledgeBases: (params?: unknown) => ['knowledge-bases', params] as const,
  knowledgeBase: (id: string) => ['knowledge-base', id] as const,
  projectFiles: (projectId: string, parentId?: string) =>
    ['project-files', projectId, parentId ?? 'root'] as const,
  sessions: (params?: unknown) => ['sessions', params] as const,
  session: (id: string) => ['session', id] as const,
}

export type JobResponse = Schemas['JobResponse']
export type ProjectResponse = Schemas['ProjectResponse']
export type ArtifactResponse = Schemas['ArtifactResponse']
export type BatchResponse = Schemas['BatchResponse']
export type TemplateResponse = Schemas['mtcasp__interfaces__api__schemas__TemplateResponse']
export type ApplicationResponse = Schemas['ApplicationResponse']
export type QuotaResponse = Schemas['QuotaResponse']
export type UsageGroupResponse = Schemas['UsageGroupResponse']
export type UsageRecordResponse = Schemas['UsageRecordResponse']
export type CostEstimateResponse = Schemas['CostEstimateResponse']
export type JobEventResponse = Schemas['JobEventResponse']
export type GroupResponse = Schemas['GroupResponse']
export type WorkflowRunResponse = Schemas['WorkflowRunResponse']
export type AuditLogResponse = Schemas['AuditLogResponse']
