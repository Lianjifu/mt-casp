/**
 * 资源规格滑块。
 *
 * **滑块与数字输入联动**——滑块给手感，数字给精确值；
 * 两者共用一份状态，改谁都会更新另一个。
 */

import { Col, InputNumber, Row, Slider, Typography } from 'antd'

export interface ResourceSpec {
  cpu_cores: number
  mem_mb: number
  gpu_count: number
  max_runtime_seconds: number
}

interface ResourceSliderProps {
  value: ResourceSpec
  onChange: (value: ResourceSpec) => void
  /** 各维度的可选范围 */
  bounds?: Partial<Record<keyof ResourceSpec, { min: number; max: number; step?: number }>>
  /** 配额余量——超出会标红 */
  remaining?: { cpu_cores?: number; gpu_count?: number }
}

const DEFAULT_BOUNDS: NonNullable<ResourceSliderProps['bounds']> = {
  cpu_cores: { min: 1, max: 256, step: 1 },
  mem_mb: { min: 1024, max: 1_048_576, step: 1024 },
  gpu_count: { min: 0, max: 8, step: 1 },
  max_runtime_seconds: { min: 300, max: 604_800, step: 300 },
}

function row(
  label: string,
  value: number,
  min: number,
  max: number,
  step: number,
  unit: string,
  over: boolean,
  onChange: (next: number) => void,
) {
  return (
    <Row gutter={16} align="middle" style={{ marginBottom: 12 }}>
      <Col span={6}>
        <Typography.Text>{label}</Typography.Text>
      </Col>
      <Col span={12}>
        <Slider
          min={min}
          max={max}
          step={step}
          value={value}
          onChange={onChange}
          tooltip={{ formatter: (current) => `${current} ${unit}` }}
        />
      </Col>
      <Col span={6}>
        <InputNumber
          min={min}
          max={max}
          step={step}
          value={value}
          onChange={(next) => onChange(next ?? min)}
          style={{ width: '100%' }}
          status={over ? 'error' : undefined}
        />
        <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
          {unit}
        </Typography.Text>
      </Col>
    </Row>
  )
}

export function ResourceSlider({ value, onChange, bounds, remaining }: ResourceSliderProps) {
  const limits = { ...DEFAULT_BOUNDS, ...bounds }

  const cpuBound = limits.cpu_cores ?? DEFAULT_BOUNDS.cpu_cores!
  const memBound = limits.mem_mb ?? DEFAULT_BOUNDS.mem_mb!
  const gpuBound = limits.gpu_count ?? DEFAULT_BOUNDS.gpu_count!
  const timeBound = limits.max_runtime_seconds ?? DEFAULT_BOUNDS.max_runtime_seconds!

  return (
    <div>
      {row(
        'CPU 核数',
        value.cpu_cores,
        cpuBound.min,
        cpuBound.max,
        cpuBound.step ?? 1,
        '核',
        (remaining?.cpu_cores ?? Infinity) < value.cpu_cores,
        (next) => onChange({ ...value, cpu_cores: next }),
      )}
      {row(
        '内存',
        value.mem_mb,
        memBound.min,
        memBound.max,
        memBound.step ?? 1024,
        'MB',
        false,
        (next) => onChange({ ...value, mem_mb: next }),
      )}
      {row(
        'GPU 数',
        value.gpu_count,
        gpuBound.min,
        gpuBound.max,
        gpuBound.step ?? 1,
        '卡',
        (remaining?.gpu_count ?? Infinity) < value.gpu_count,
        (next) => onChange({ ...value, gpu_count: next }),
      )}
      {row(
        '最长运行时间',
        value.max_runtime_seconds,
        timeBound.min,
        timeBound.max,
        timeBound.step ?? 300,
        '秒',
        false,
        (next) => onChange({ ...value, max_runtime_seconds: next }),
      )}
    </div>
  )
}
