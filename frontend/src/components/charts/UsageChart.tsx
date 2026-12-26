/**
 * 图表封装。
 *
 * **按需引入 ECharts**——整包引入会让首屏体积大出不少。
 */

import ReactECharts from 'echarts-for-react'
import type { EChartsOption } from 'echarts'

export interface SeriesPoint {
  name: string
  value: number
}

interface ChartProps {
  option: EChartsOption
  height?: number
}

/** 折线图：用量随时间的变化。 */
export function LineChart({ option, height = 280 }: ChartProps) {
  return <ReactECharts option={option} style={{ height }} notMerge lazyUpdate />
}

/** 柱状图：Top N 排行。 */
export function BarChart({ option, height = 280 }: ChartProps) {
  return <ReactECharts option={option} style={{ height }} notMerge lazyUpdate />
}

/** 饼图：占比。 */
export function PieChart({ option, height = 280 }: ChartProps) {
  return <ReactECharts option={option} style={{ height }} notMerge lazyUpdate />
}

/** 统一的坐标轴与提示框样式。 */
export const baseOption = {
  tooltip: { trigger: 'axis' as const },
  grid: { left: 48, right: 24, top: 32, bottom: 32 },
}
