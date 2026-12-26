/** 主题与密度常量（设计文档 §7）。 */

export const BRAND_COLOR = '#1668dc'

export const TABLE_DENSITY = {
  small: 'small' as const,
  middle: 'middle' as const,
}

/** 表格里的数字右对齐并用等宽数字——纵向扫读时列才对得齐。 */
export const NUMERIC_CELL_STYLE = {
  textAlign: 'right' as const,
  fontVariantNumeric: 'tabular-nums' as const,
}
