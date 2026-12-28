/**
 * 路由表。
 *
 * **门户与管理后台两套布局**，管理后台统一挂在 `/admin` 前缀下。
 *
 * **管理后台的守卫是逐路由的**，不是整个前缀套一层：
 * 平台级页面（租户、集群、配额……）要平台管理员，
 * 而"组织与权限"这一组是租户级的，租户管理员也得能进。
 */

import { createBrowserRouter, Navigate } from 'react-router-dom'

import { RequireAuth, RequireCapability, RequirePlatformAdmin } from '@/app/guards'
import { AdminLayout } from '@/app/layouts/AdminLayout'
import { PortalLayout } from '@/app/layouts/PortalLayout'
import { ChangePasswordPage } from '@/features/auth/ChangePasswordPage'
import { ForbiddenPage } from '@/features/auth/ForbiddenPage'
import { LoginPage } from '@/features/auth/LoginPage'
import { NotFoundPage } from '@/features/auth/NotFoundPage'
import { AuditPage } from '@/features/admin/AuditPage'
import { ClustersPage } from '@/features/admin/ClustersPage'
import { MembersPage } from '@/features/admin/MembersPage'
import { PlatformSettingsPage } from '@/features/admin/PlatformSettingsPage'
import { PriceBooksPage } from '@/features/admin/PriceBooksPage'
import { QuotasPage } from '@/features/admin/QuotasPage'
import { ResourcePoolsPage } from '@/features/admin/ResourcePoolsPage'
import { TemplatesPage } from '@/features/admin/TemplatesPage'
import { TenantDetailPage } from '@/features/admin/TenantDetailPage'
import { TenantsPage } from '@/features/admin/TenantsPage'
import { UsersPage } from '@/features/admin/UsersPage'
import { ApplicationDetailPage } from '@/features/catalog/ApplicationDetailPage'
import { CatalogPage } from '@/features/catalog/CatalogPage'
import { DashboardPage } from '@/features/dashboard/DashboardPage'
import { ArtifactSearchPage } from '@/features/files/ArtifactSearchPage'
import { FileManagerPage } from '@/features/files/FileManagerPage'
import { BatchCreatePage } from '@/features/batch/BatchCreatePage'
import { BatchDetailPage } from '@/features/batch/BatchDetailPage'
import { BatchListPage } from '@/features/batch/BatchListPage'
import { GroupsPage } from '@/features/groups/GroupsPage'
import { JobCreatePage } from '@/features/job-create/JobCreatePage'
import { JobDetailPage } from '@/features/job-center/JobDetailPage'
import { JobListPage } from '@/features/job-center/JobListPage'
import { KnowledgeBaseDetailPage } from '@/features/knowledge/KnowledgeBaseDetailPage'
import { KnowledgeBaseListPage } from '@/features/knowledge/KnowledgeBaseListPage'
import { PermissionsPage } from '@/features/permissions/PermissionsPage'
import { ProjectDetailPage } from '@/features/projects/ProjectDetailPage'
import { ProjectListPage } from '@/features/projects/ProjectListPage'
import { SessionDetailPage } from '@/features/sessions/SessionDetailPage'
import { SessionListPage } from '@/features/sessions/SessionListPage'
import { UsagePage } from '@/features/usage/UsagePage'
import { WorkflowCreatePage } from '@/features/workflows/WorkflowCreatePage'
import { WorkflowDetailPage } from '@/features/workflows/WorkflowDetailPage'
import { WorkflowListPage } from '@/features/workflows/WorkflowListPage'
import { useIsPlatformAdmin } from '@/store/auth'

export const router = createBrowserRouter([
  { path: '/login', element: <LoginPage /> },
  { path: '/403', element: <ForbiddenPage /> },
  { path: '/404', element: <NotFoundPage /> },
  {
    path: '/change-password',
    element: (
      <RequireAuth>
        <ChangePasswordPage />
      </RequireAuth>
    ),
  },
  {
    path: '/',
    element: (
      <RequireAuth>
        <PortalLayout />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <DashboardPage /> },
      { path: 'projects', element: <ProjectListPage /> },
      { path: 'projects/:projectId', element: <ProjectDetailPage /> },
      { path: 'catalog', element: <CatalogPage /> },
      { path: 'catalog/applications/:applicationId', element: <ApplicationDetailPage /> },
      { path: 'jobs', element: <JobListPage /> },
      {
        path: 'jobs/new',
        element: (
          <RequireCapability capability="job.submit">
            <JobCreatePage />
          </RequireCapability>
        ),
      },
      { path: 'jobs/:jobId', element: <JobDetailPage /> },
      {
        path: 'workflows',
        element: (
          <RequireCapability capability="job.submit">
            <WorkflowListPage />
          </RequireCapability>
        ),
      },
      {
        path: 'workflows/new',
        element: (
          <RequireCapability capability="job.submit">
            <WorkflowCreatePage />
          </RequireCapability>
        ),
      },
      { path: 'workflows/:workflowId', element: <WorkflowDetailPage /> },
      {
        path: 'batches/new',
        element: (
          <RequireCapability capability="batch.create">
            <BatchCreatePage />
          </RequireCapability>
        ),
      },
      { path: 'batches', element: <BatchListPage /> },
      { path: 'batches/:batchId', element: <BatchDetailPage /> },
      {
        path: 'usage',
        element: (
          <RequireCapability capability="usage.read">
            <UsagePage />
          </RequireCapability>
        ),
      },
      {
        path: 'files',
        element: (
          <RequireCapability capability="file.read">
            <FileManagerPage />
          </RequireCapability>
        ),
      },
      {
        path: 'artifacts',
        element: (
          <RequireCapability capability="file.read">
            <ArtifactSearchPage />
          </RequireCapability>
        ),
      },
      {
        path: 'knowledge',
        element: (
          <RequireCapability capability="knowledge.read">
            <KnowledgeBaseListPage />
          </RequireCapability>
        ),
      },
      {
        path: 'knowledge/:kbId',
        element: (
          <RequireCapability capability="knowledge.read">
            <KnowledgeBaseDetailPage />
          </RequireCapability>
        ),
      },
      {
        path: 'sessions',
        element: (
          <RequireCapability capability="session.read">
            <SessionListPage />
          </RequireCapability>
        ),
      },
      {
        path: 'sessions/:sessionId',
        element: (
          <RequireCapability capability="session.read">
            <SessionDetailPage />
          </RequireCapability>
        ),
      },
    ],
  },
  {
    path: '/admin',
    element: (
      <RequireAuth>
        <AdminLayout />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <AdminIndex /> },
      /*
       * 平台级页面：只有平台管理员能进。
       *
       * **守卫挂在每个路由上，而不是整个 ``/admin`` 外层**——
       * 因为"组织与权限"这一组是租户级的，租户管理员也要用；
       * 外面套一层平台管理员守卫的话，租户管理员连门都进不来。
       */
      {
        path: 'tenants',
        element: (
          <RequirePlatformAdmin>
            <TenantsPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'tenants/:tenantId',
        element: (
          <RequirePlatformAdmin>
            <TenantDetailPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'clusters',
        element: (
          <RequirePlatformAdmin>
            <ClustersPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'resource-pools',
        element: (
          <RequirePlatformAdmin>
            <ResourcePoolsPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'quotas',
        element: (
          <RequirePlatformAdmin>
            <QuotasPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'price-books',
        element: (
          <RequirePlatformAdmin>
            <PriceBooksPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'templates',
        element: (
          <RequirePlatformAdmin>
            <TemplatesPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'audit',
        element: (
          <RequirePlatformAdmin>
            <AuditPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'settings',
        element: (
          <RequirePlatformAdmin>
            <PlatformSettingsPage />
          </RequirePlatformAdmin>
        ),
      },
      {
        path: 'users',
        element: (
          <RequirePlatformAdmin>
            <UsersPage />
          </RequirePlatformAdmin>
        ),
      },
      /*
       * 课题组与权限管理跟着"组织与权限"这一组搬进管理后台。
       *
       * **它们是租户级的**——租户管理员管自己租户的课题组，
       * 所以按能力放行，不按平台管理员身份。
       */
      {
        path: 'groups',
        element: (
          <RequireCapability capability="group.manage">
            <GroupsPage />
          </RequireCapability>
        ),
      },
      {
        path: 'permissions',
        element: (
          <RequireCapability capability="group.manage">
            <PermissionsPage />
          </RequireCapability>
        ),
      },
      {
        path: 'members',
        element: (
          <RequireCapability capability="group.manage">
            <MembersPage />
          </RequireCapability>
        ),
      },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
])

/**
 * 管理后台首页。
 *
 * **按身份落到不同的默认页**——平台管理员先进租户管理，
 * 租户管理员先进课题组；直接所有人都跳租户管理的话，
 * 租户管理员会一头撞在 403 上。
 */
function AdminIndex() {
  const isAdmin = useIsPlatformAdmin()
  return <Navigate to={isAdmin ? '/admin/tenants' : '/admin/groups'} replace />
}
