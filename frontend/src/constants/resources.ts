/**
 * 可计价资源类型。
 *
 * **与后端价簿的资源枚举一一对应**——后端加了新类型这里一起改，
 * 不允许前端自造名字，页面上只出现中文标签。
 */

export interface ResourceTypeMeta {
  value: string
  label: string
  unit: string
}

export const RESOURCE_TYPES: ResourceTypeMeta[] = [
  { value: 'CPU_CORE_HOUR', label: 'CPU 核时', unit: '核·小时' },
  { value: 'GPU_HOUR', label: 'GPU 卡时', unit: '卡·小时' },
  { value: 'MEM_GB_HOUR', label: '内存 GB 时', unit: 'GB·小时' },
  { value: 'STORAGE_GB_MONTH', label: '存储 GB 月', unit: 'GB·月' },
]

export const RESOURCE_TYPE_LABEL: Record<string, string> = Object.fromEntries(
  RESOURCE_TYPES.map((item) => [item.value, item.label]),
)

/** 未知资源类型的兜底。 */
export function resourceTypeLabel(value: string): string {
  return RESOURCE_TYPE_LABEL[value] ?? value
}
