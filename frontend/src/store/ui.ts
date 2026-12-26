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
