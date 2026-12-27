/** 界面偏好：表格密度、侧栏折叠、主题。 */

import { create } from 'zustand'
import { persist } from 'zustand/middleware'

type Density = 'small' | 'middle'
type ThemeMode = 'light' | 'dark' | 'system'

interface UiState {
  density: Density
  siderCollapsed: boolean
  themeMode: ThemeMode
  setDensity: (density: Density) => void
  toggleSider: () => void
  setThemeMode: (mode: ThemeMode) => void
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      density: 'middle',
      siderCollapsed: false,
      themeMode: 'system',
      setDensity: (density) => set({ density }),
      toggleSider: () => set((state) => ({ siderCollapsed: !state.siderCollapsed })),
      setThemeMode: (themeMode) => set({ themeMode }),
    }),
    { name: 'mtcasp.ui' },
  ),
)

/**
 * 系统偏好是否要暗色。
 *
 * **``system`` 模式要跟着系统实时变**——用户在系统设置里切换，
 * 页面应当立刻跟上，而不是要刷新一次。
 */
export function systemPrefersDark(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) {
    return false
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches
}

/** 解析出实际生效的主题——``system`` 落到系统偏好上。 */
export function resolveTheme(mode: ThemeMode): 'light' | 'dark' {
  if (mode === 'system') {
    return systemPrefersDark() ? 'dark' : 'light'
  }
  return mode
}
