/** 配额接口。 */

import { useQuery } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { queryKeys } from './common'

export type QuotaResponse = Schemas['QuotaResponse']

export function fetchQuotas(): Promise<QuotaResponse> {
  return api.get<QuotaResponse>('/api/v1/quotas')
}

export function useQuotas() {
  return useQuery({
    queryKey: queryKeys.quotas(),
    queryFn: fetchQuotas,
    staleTime: 15_000,
  })
}
