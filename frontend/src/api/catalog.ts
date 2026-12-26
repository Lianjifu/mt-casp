/** 软件、版本与模板接口。 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { queryKeys } from './common'

export type ApplicationVersionResponse = Schemas['ApplicationVersionResponse']
export type TemplateResponse = Schemas['mtcasp__interfaces__api__schemas__TemplateResponse']
export type ValidationResponse = Schemas['ValidationResponse']

export function fetchApplications() {
  return api.get<Schemas['ApplicationResponse'][]>('/api/v1/applications')
}

export function fetchApplicationVersions(applicationId: string) {
  return api.get<ApplicationVersionResponse[]>(`/api/v1/applications/${applicationId}/versions`)
}

export function fetchTemplates(applicationId?: string) {
  return api.get<TemplateResponse[]>('/api/v1/templates', {
    query: applicationId ? { application_id: applicationId } : undefined,
  })
}

export function fetchTemplate(templateVersionId: string) {
  return api.get<TemplateResponse>(`/api/v1/templates/${templateVersionId}`)
}

/** 提交前预校验——一次报出全部问题，不逐个报错。 */
export function validateTemplate(
  templateVersionId: string,
  payload: { parameters: Record<string, unknown>; resource_request?: unknown; input_roles: string[] },
) {
  return api.post<ValidationResponse>(`/api/v1/templates/${templateVersionId}/validate`, payload)
}

export function useApplications() {
  return useQuery({
    queryKey: queryKeys.applications(),
    queryFn: fetchApplications,
    staleTime: 60_000,
  })
}

export function useApplicationVersions(applicationId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.applicationVersions(applicationId ?? ''),
    queryFn: () => fetchApplicationVersions(applicationId as string),
    enabled: Boolean(applicationId),
    staleTime: 60_000,
  })
}

export function useTemplates(applicationId?: string) {
  return useQuery({
    queryKey: queryKeys.templates(applicationId),
    queryFn: () => fetchTemplates(applicationId),
    staleTime: 60_000,
  })
}

export function useTemplate(templateVersionId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.template(templateVersionId ?? ''),
    queryFn: () => fetchTemplate(templateVersionId as string),
    enabled: Boolean(templateVersionId),
    staleTime: 60_000,
  })
}
