/** 界面偏好：表格密度、侧栏折叠、主题。 */

import { create } from 'zustand'
import { persist } from 'zustand/middleware'

type Density = 'small' | 'middle'
export type ThemeMode = 'light' | 'dark' | 'system'

interface UiState {
  density: Density
  siderCollapsed: boolean
  themeMode: ThemeMode
  /** 系统当前是不是暗色——``themeMode`` 为 ``system`` 时以它为准 */
  systemDark: boolean
  setDensity: (density: Density) => void
  toggleSider: () => void
  setThemeMode: (mode: ThemeMode) => void
  setSystemDark: (dark: boolean) => void
  /** 在亮色与暗色之间切换——从 ``system`` 出发时落到它的反面 */
  toggleTheme: () => void
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      density: 'middle',
      siderCollapsed: false,
      themeMode: 'system',
      systemDark: false,
      setDensity: (density) => set({ density }),
      toggleSider: () => set((state) => ({ siderCollapsed: !state.siderCollapsed })),
      setThemeMode: (themeMode) => set({ themeMode }),
      setSystemDark: (systemDark) => set({ systemDark }),
      toggleTheme: () =>
        set((state) => {
          const current = state.themeMode === 'system' ? state.systemDark : state.themeMode === 'dark'
          return { themeMode: current ? 'light' : 'dark' }
        }),
    }),
    {
      name: 'mtcasp.ui',
      /** 只存用户偏好——系统主题是当下的事实，不该被持久化后当成旧的 */
      partialize: (state) => ({
        density: state.density,
        siderCollapsed: state.siderCollapsed,
        themeMode: state.themeMode,
      }),
    },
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
export function resolveTheme(mode: ThemeMode, systemDark: boolean): 'light' | 'dark' {
  if (mode === 'system') {
    return systemDark ? 'dark' : 'light'
  }
  return mode
}
