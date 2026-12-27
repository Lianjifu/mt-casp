/** 科研门户布局。 */

import { AppShell } from './AppShell'
import { PORTAL_MENU } from '../menus'

export function PortalLayout() {
  return <AppShell title="mt-casp · 算力调度" menu={PORTAL_MENU} workspace="portal" />
}
