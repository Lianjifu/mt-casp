/**
 * 软件目录的展示元数据。
 *
 * **分类色与图标集中在这里**——目录页和详情页都按分类上色，
 * 两处各写一份的话，改颜色就会漏掉一处。
 *
 * **一个分类一套色**——用户扫一眼就知道是哪个领域。
 */

import {
  ApartmentOutlined,
  BuildOutlined,
  ClusterOutlined,
  ExperimentOutlined,
  FireOutlined,
} from '@ant-design/icons'
import type { ReactNode } from 'react'

export interface CategoryStyle {
  color: string
  icon: ReactNode
}

const CATEGORY_STYLE: Record<string, CategoryStyle> = {
  电子结构: {
    color: 'linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%)',
    icon: <ClusterOutlined />,
  },
  分子动力学: {
    color: 'linear-gradient(135deg, #16a34a 0%, #15803d 100%)',
    icon: <ExperimentOutlined />,
  },
  计算流体力学: {
    color: 'linear-gradient(135deg, #0ea5e9 0%, #0369a1 100%)',
    icon: <FireOutlined />,
  },
  多物理场: {
    color: 'linear-gradient(135deg, #7c3aed 0%, #6d28d9 100%)',
    icon: <ApartmentOutlined />,
  },
  结构力学: {
    color: 'linear-gradient(135deg, #d97706 0%, #b45309 100%)',
    icon: <BuildOutlined />,
  },
}

const DEFAULT_CATEGORY_STYLE: CategoryStyle = {
  color: 'linear-gradient(135deg, #64748b 0%, #475569 100%)',
  icon: <ExperimentOutlined />,
}

/**
 * 分类的展示顺序。
 *
 * **物理分类在前，演示与其它在后**——目录是给仿真用的，
 * 演示软件不该排在第一位。
 */
export const CATEGORY_ORDER = [
  '电子结构',
  '分子动力学',
  '计算流体力学',
  '多物理场',
  '结构力学',
]

/**
 * 分类排序——已列出的物理分类按既定顺序在前，其余按名称排在后面。
 */
export function compareCategory(a: string, b: string): number {
  const indexA = CATEGORY_ORDER.indexOf(a)
  const indexB = CATEGORY_ORDER.indexOf(b)
  if (indexA >= 0 && indexB >= 0) {
    return indexA - indexB
  }
  if (indexA >= 0) {
    return -1
  }
  if (indexB >= 0) {
    return 1
  }
  return a.localeCompare(b, 'zh-CN')
}

export function categoryStyle(category: string | undefined): CategoryStyle {
  return (category && CATEGORY_STYLE[category]) || DEFAULT_CATEGORY_STYLE
}

/** 许可类型的中文说法。 */
const LICENSE_TYPE_LABEL: Record<string, string> = {
  COMMERCIAL: '商业软件',
  OPEN_SOURCE: '开源软件',
  INTERNAL: '平台内置',
}

export function licenseTypeLabel(licenseType: string | undefined): string {
  if (!licenseType) {
    return '—'
  }
  return LICENSE_TYPE_LABEL[licenseType] ?? licenseType
}
