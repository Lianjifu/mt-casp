/**
 * 作业创建向导的草稿。
 *
 * **草稿落 localStorage**——用户填了一半被叫走，回来还要重填是体验灾难；
 * 幂等键也存这里，网络重试复用同一个键，不会重复提交。
 */

import { create } from 'zustand'
import { persist } from 'zustand/middleware'

/** 已上传的输入文件。 */
export interface DraftInput {
  artifactId: string
  filename: string
  size: number
}

export interface JobDraft {
  projectId: string | null
  templateVersionId: string | null
  applicationVersionId: string | null
  parameters: Record<string, unknown>
  /** 输入文件：角色 → 已上传产物 */
  inputs: Record<string, DraftInput>
  resourceRequest: {
    cpu_cores?: number
    mem_mb?: number
    gpu_count?: number
    gpu_type?: string
    max_runtime_seconds?: number
  }
  priority: number
  idempotencyKey: string
  name: string | null
}

function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID()
  }
  return `job-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function emptyDraft(): JobDraft {
  return {
    projectId: null,
    templateVersionId: null,
    applicationVersionId: null,
    parameters: {},
    inputs: {},
    resourceRequest: {},
    priority: 100,
    idempotencyKey: newIdempotencyKey(),
    name: null,
  }
}

interface JobDraftState {
  draft: JobDraft
  setDraft: (patch: Partial<JobDraft>) => void
  resetDraft: () => void
}

export const useJobDraftStore = create<JobDraftState>()(
  persist(
    (set) => ({
      draft: emptyDraft(),
      setDraft: (patch) => set((state) => ({ draft: { ...state.draft, ...patch } })),
      resetDraft: () => set({ draft: emptyDraft() }),
    }),
    { name: 'mtcasp.jobDraft' },
  ),
)
