/** 管理后台布局。 */

import { AppShell } from './AppShell'
import { ADMIN_MENU } from '../menus'

export function AdminLayout() {
  return <AppShell title="mt-casp · 管理后台" menu={ADMIN_MENU} workspace="admin" />
}
