/**
 * 成员选择器。
 *
 * **让人挑，不要让人抄 UUID**——以前加人进组只能手填用户 ID，
 * 用户得先去别处找到自己的 ID 再抄进来，抄错了还查不出原因。
 * 这里按姓名或邮箱搜，选中就带出用户 ID。
 *
 * **只显示当前租户的成员**——别租户的人不该出现在这里。
 */

import { Select } from 'antd'

import { useTenantUsers } from '@/api/members'

interface UserSelectProps {
  value?: string
  onChange?: (userId: string) => void
  /** 已经在这个名单里的人不再出现——加成员时排除已有成员 */
  exclude?: string[]
  placeholder?: string
  disabled?: boolean
  style?: React.CSSProperties
}

export function UserSelect({
  value,
  onChange,
  exclude = [],
  placeholder = '选择成员',
  disabled,
  style,
}: UserSelectProps) {
  const users = useTenantUsers()

  const options = (users.data ?? [])
    .filter((user) => !exclude.includes(user.id))
    .map((user) => ({
      value: user.id,
      label: user.display_name,
      /** 邮箱作为搜索关键字——用户往往只记得邮箱 */
      searchText: `${user.display_name} ${user.email}`,
      email: user.email,
    }))

  return (
    <Select
      showSearch
      allowClear
      optionFilterProp="searchText"
      placeholder={placeholder}
      disabled={disabled}
      style={style}
      value={value}
      onChange={onChange}
      loading={users.isLoading}
      options={options}
      optionRender={(option) => (
        <div>
          <div>{option.label}</div>
          <div style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>
            {(option.data as { email?: string }).email}
          </div>
        </div>
      )}
    />
  )
}
