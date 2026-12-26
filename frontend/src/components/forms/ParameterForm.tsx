/**
 * 由 JSON Schema 动态渲染的参数表单。
 *
 * 模板的 `spec.parameters` 就是数据源——**新增模板不需要改前端代码**。
 * MVP 只支持 number / integer / string / enum / boolean 五种基础类型，
 * 其余类型降级为文本输入并提示用 JSON 编辑（设计文档 §11 的取舍）。
 */

import { Form, Input, InputNumber, Select, Switch } from 'antd'
import type { Rule } from 'antd/es/form'
import type { ReactNode } from 'react'

export interface PropertySchema {
  type?: string
  title?: string
  description?: string
  enum?: unknown[]
  default?: unknown
  minimum?: number
  maximum?: number
  exclusiveMinimum?: number
  exclusiveMaximum?: number
  unit?: string
  format?: string
}

export interface ParameterSchema {
  type?: string
  properties?: Record<string, PropertySchema>
  required?: string[]
}

function renderInput(name: string, prop: PropertySchema): ReactNode {
  const type = prop.type ?? 'string'
  if (Array.isArray(prop.enum) && prop.enum.length > 0) {
    return (
      <Select
        placeholder={`请选择 ${prop.title ?? name}`}
        options={prop.enum.map((item) => ({
          value: typeof item === 'string' ? item : JSON.stringify(item),
          label: typeof item === 'string' ? item : JSON.stringify(item),
        }))}
      />
    )
  }
  if (type === 'boolean') {
    return <Switch />
  }
  if (type === 'number' || type === 'integer') {
    return (
      <InputNumber
        style={{ width: '100%' }}
        min={prop.minimum ?? prop.exclusiveMinimum}
        max={prop.maximum ?? prop.exclusiveMaximum}
        step={type === 'integer' ? 1 : undefined}
        placeholder={prop.title ?? name}
        addonAfter={prop.unit}
      />
    )
  }
  return <Input placeholder={prop.title ?? name} />
}

/** 字段级校验规则——越界、必填都在前端先拦一道。 */
function buildRules(name: string, prop: PropertySchema, required: boolean) {
  const rules: Rule[] = []
  if (required) {
    rules.push({ required: true, message: `${prop.title ?? name} 是必填项` })
  }
  if (prop.type === 'number' || prop.type === 'integer') {
    if (prop.minimum !== undefined || prop.exclusiveMinimum !== undefined) {
      const min = prop.minimum ?? prop.exclusiveMinimum
      rules.push({ type: 'number', min: min as number, message: `不能小于 ${min}` })
    }
    if (prop.maximum !== undefined || prop.exclusiveMaximum !== undefined) {
      const max = prop.maximum ?? prop.exclusiveMaximum
      rules.push({ type: 'number', max: max as number, message: `不能大于 ${max}` })
    }
  }
  return rules
}

export function ParameterForm({ schema }: { schema?: ParameterSchema | null }) {
  const properties = schema?.properties ?? {}
  const required = schema?.required ?? []
  const entries = Object.entries(properties)

  if (entries.length === 0) {
    return null
  }

  return (
    <>
      {entries.map(([name, prop]) => (
        <Form.Item
          key={name}
          name={name}
          label={prop.title ?? name}
          extra={prop.description ?? (prop.unit ? `单位：${prop.unit}` : undefined)}
          rules={buildRules(name, prop, required.includes(name))}
        >
          {renderInput(name, prop)}
        </Form.Item>
      ))}
    </>
  )
}

/** 从 Schema 里取出参数默认值——向导的初值。 */
export function defaultParameters(schema?: ParameterSchema | null): Record<string, unknown> {
  const result: Record<string, unknown> = {}
  for (const [name, prop] of Object.entries(schema?.properties ?? {})) {
    if (prop.default !== undefined) {
      result[name] = prop.default
    }
  }
  return result
}
