/**
 * 模板 spec 的解析。
 *
 * **后端 spec 的结构**（见 `TemplateVersion` 实体文档）：
 * ```
 * {
 *   "parameters": {<JSON Schema>},   # 参数校验规则
 *   "defaults": {"steps": 100},      # 默认值
 *   "required_inputs": ["structure"],# 必需输入文件的角色
 *   "flags": {...}, "entry_arguments": [...]
 * }
 * ```
 * 前端多处要读这三个字段，口径散开会读错——统一在这里解析。
 */

import type { ParameterSchema } from '@/components/forms/ParameterForm'

export interface TemplateSpec {
  /** 参数的 JSON Schema——`properties` 与 `required` 都在里面。 */
  schema: ParameterSchema
  /** 参数默认值。 */
  defaults: Record<string, unknown>
  /** 必需输入文件的角色。 */
  requiredInputs: string[]
}

export function parseTemplateSpec(spec: unknown): TemplateSpec {
  const raw = (spec ?? {}) as {
    parameters?: ParameterSchema
    defaults?: Record<string, unknown>
    required_inputs?: string[]
  }
  return {
    schema: raw.parameters ?? {},
    defaults: raw.defaults ?? {},
    requiredInputs: raw.required_inputs ?? [],
  }
}
