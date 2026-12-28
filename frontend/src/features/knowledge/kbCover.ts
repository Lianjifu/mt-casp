/**
 * 知识库封面色。
 *
 * **同一个库每次进来颜色都一样**——扫一眼就知道自己在哪个库里，
 * 不用读名字。色相由标识哈希决定，不随排序变化。
 */

/** 封面色板。**同一套色里挑，不给每个库单独配色**——散了就乱。 */
export const COVER_COLORS = [
  'linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%)',
  'linear-gradient(135deg, #0ea5e9 0%, #0369a1 100%)',
  'linear-gradient(135deg, #16a34a 0%, #15803d 100%)',
  'linear-gradient(135deg, #d97706 0%, #b45309 100%)',
  'linear-gradient(135deg, #7c3aed 0%, #6d28d9 100%)',
  'linear-gradient(135deg, #db2777 0%, #be185d 100%)',
]

/** 按标识定封面色。 */
export function coverOf(slug: string): string {
  let hash = 0
  for (let index = 0; index < slug.length; index += 1) {
    hash = (hash * 31 + slug.charCodeAt(index)) % 9973
  }
  return COVER_COLORS[hash % COVER_COLORS.length]
}
