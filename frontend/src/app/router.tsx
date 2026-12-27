/**
 * 路由表。
 *
 * **门户与管理后台两套布局**，管理后台统一挂在 `/admin` 前缀下，
 * 平台管理员之外的人进不去。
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
import { PlatformSettingsPage } from '@/features/admin/PlatformSettingsPage'
import { PriceBooksPage } from '@/features/admin/PriceBooksPage'
import { QuotasPage } from '@/features/admin/QuotasPage'
import { ResourcePoolsPage } from '@/features/admin/ResourcePoolsPage'
import { TemplatesPage } from '@/features/admin/TemplatesPage'
import { TenantDetailPage } from '@/features/admin/TenantDetailPage'
import { TenantsPage } from '@/features/admin/TenantsPage'
import { ApplicationDetailPage } from '@/features/catalog/ApplicationDetailPage'
import { CatalogPage } from '@/features/catalog/CatalogPage'
import { DashboardPage } from '@/features/dashboard/DashboardPage'
import { ArtifactSearchPage } from '@/features/files/ArtifactSearchPage'
import { BatchCreatePage } from '@/features/batch/BatchCreatePage'
import { BatchDetailPage } from '@/features/batch/BatchDetailPage'
import { BatchListPage } from '@/features/batch/BatchListPage'
import { GroupsPage } from '@/features/groups/GroupsPage'
import { JobCreatePage } from '@/features/job-create/JobCreatePage'
import { JobDetailPage } from '@/features/job-center/JobDetailPage'
import { JobListPage } from '@/features/job-center/JobListPage'
import { PermissionsPage } from '@/features/permissions/PermissionsPage'
import { ProjectDetailPage } from '@/features/projects/ProjectDetailPage'
import { ProjectListPage } from '@/features/projects/ProjectListPage'
import { UsagePage } from '@/features/usage/UsagePage'
import { WorkflowCreatePage } from '@/features/workflows/WorkflowCreatePage'
import { WorkflowDetailPage } from '@/features/workflows/WorkflowDetailPage'
import { WorkflowListPage } from '@/features/workflows/WorkflowListPage'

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
            <ArtifactSearchPage />
          </RequireCapability>
        ),
      },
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
    ],
  },
  {
    path: '/admin',
    element: (
      <RequireAuth>
        <RequirePlatformAdmin>
          <AdminLayout />
        </RequirePlatformAdmin>
      </RequireAuth>
    ),
    children: [
      { index: true, element: <Navigate to="/admin/tenants" replace /> },
      { path: 'tenants', element: <TenantsPage /> },
      { path: 'tenants/:tenantId', element: <TenantDetailPage /> },
      { path: 'clusters', element: <ClustersPage /> },
      { path: 'resource-pools', element: <ResourcePoolsPage /> },
      { path: 'quotas', element: <QuotasPage /> },
      { path: 'price-books', element: <PriceBooksPage /> },
      { path: 'templates', element: <TemplatesPage /> },
      { path: 'audit', element: <AuditPage /> },
      { path: 'settings', element: <PlatformSettingsPage /> },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
])
