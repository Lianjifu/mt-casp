/**
 * 主题令牌。
 *
 * **与 `styles/tokens.css` 一一对应**——那边管 CSS 变量，
 * 这边把同样的值喂给 AntD 的 ConfigProvider，
 * 两边一致才不会出现"卡片是白的、表格是灰的"。
 */

export const BRAND_COLOR = '#2563eb'

export const TABLE_DENSITY = {
  small: 'small' as const,
  middle: 'middle' as const,
}

/** 表格里的数字右对齐并用等宽数字——纵向扫读时列才对得齐。 */
export const NUMERIC_CELL_STYLE = {
  textAlign: 'right' as const,
  fontVariantNumeric: 'tabular-nums' as const,
}

export interface ThemeTokens {
  colorPrimary: string
  colorSuccess: string
  colorWarning: string
  colorError: string
  colorInfo: string
  colorBgBase: string
  colorBgLayout: string
  colorBgContainer: string
  colorBgElevated: string
  colorText: string
  colorTextSecondary: string
  colorTextTertiary: string
  colorBorder: string
  colorBorderSecondary: string
  colorFillAlter: string
  borderRadius: number
  borderRadiusLG: number
  fontSize: number
  fontFamily: string
  controlHeight: number
  wireframe: boolean
}

const FONT_FAMILY =
  "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Helvetica Neue', Arial, sans-serif"

export const LIGHT_TOKENS: ThemeTokens = {
  colorPrimary: BRAND_COLOR,
  colorSuccess: '#16a34a',
  colorWarning: '#d97706',
  colorError: '#dc2626',
  colorInfo: BRAND_COLOR,
  colorBgBase: '#ffffff',
  colorBgLayout: '#f7f8fa',
  colorBgContainer: '#ffffff',
  colorBgElevated: '#ffffff',
  colorText: '#16181d',
  colorTextSecondary: '#5c6472',
  colorTextTertiary: '#8a93a3',
  colorBorder: '#dfe3e9',
  colorBorderSecondary: '#e8eaee',
  colorFillAlter: '#f7f8fa',
  borderRadius: 8,
  borderRadiusLG: 12,
  fontSize: 14,
  fontFamily: FONT_FAMILY,
  controlHeight: 34,
  wireframe: false,
}

export const DARK_TOKENS: ThemeTokens = {
  colorPrimary: '#60a5fa',
  colorSuccess: '#4ade80',
  colorWarning: '#fbbf24',
  colorError: '#f87171',
  colorInfo: '#60a5fa',
  colorBgBase: '#0c0e13',
  colorBgLayout: '#0c0e13',
  colorBgContainer: '#14171e',
  colorBgElevated: '#171b23',
  colorText: '#e8eaee',
  colorTextSecondary: '#9aa3b2',
  colorTextTertiary: '#6b7484',
  colorBorder: '#2a303b',
  colorBorderSecondary: '#1e232c',
  colorFillAlter: '#1b2028',
  borderRadius: 8,
  borderRadiusLG: 12,
  fontSize: 14,
  fontFamily: FONT_FAMILY,
  controlHeight: 34,
  wireframe: false,
}
