/**
 * 游标分页。
 *
 * **后端返回的是游标，不是页码**——`next_cursor` 编码了最后一条的
 * `(created_at, id)`。所以"加载下一页"要传上一页的游标，
 * 不能自己算偏移量。
 *
 * 旧代码到处写 ``pagination={false}`` 再显示一个"还有更多结果"的标签，
 * 却没有任何加载下一页的入口——第 51 条任务永远看不到。
 * 这个 hook 把"累积 + 加载更多"收在一处。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { api, type QueryValue } from '@/api/client'
import type { Page } from '@/api/common'

export interface CursorPageOptions {
  /** 查询参数——游标与它一起传 */
  query?: Record<string, QueryValue>
  /** 每页条数 */
  limit?: number
  /** 是否加载 */
  enabled?: boolean
}

export interface CursorPageResult<T> {
  /** 累积到当前为止的全部条目 */
  items: T[]
  /** 是否还有下一页 */
  hasMore: boolean
  /** 正在加载更多 */
  loadingMore: boolean
  /** 首次加载 */
  loading: boolean
  error: Error | null
  /** 加载下一页；没有下一页时是空操作 */
  loadMore: () => void
  /** 重新从头加载——筛选条件变了或要刷新时用 */
  reset: () => void
}

/**
 * 游标分页的数据加载。
 *
 * **不用 react-query**——游标是"累积"语义，
 * react-query"按 key 缓存一页"的模型套不上。
 * 筛选条件变化时靠 key 变化重新从头拿。
 */
export function useCursorPage<T>(
  path: string,
  options: CursorPageOptions = {},
): CursorPageResult<T> {
  const { query, limit = 50, enabled = true } = options

  const [items, setItems] = useState<T[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  // 筛选条件变了就从头来——key 变了即重置
  const key = JSON.stringify({ path, query: query ?? {}, limit })
  const [currentKey, setCurrentKey] = useState(key)

  // 连续点"加载更多"不该发出多个请求
  const inFlight = useRef(false)
  const requestKey = useRef(key)

  const load = useCallback(
    async (targetKey: string, nextCursor: string | null, append: boolean) => {
      if (inFlight.current) {
        return
      }
      inFlight.current = true
      if (append) {
        setLoadingMore(true)
      } else {
        setLoading(true)
      }
      setError(null)
      try {
        const page = await api.get<Page<T>>(path, {
          query: { ...(query ?? {}), limit, cursor: nextCursor ?? undefined },
        })
        // 请求期间条件又变了——这次结果作废
        if (requestKey.current !== targetKey) {
          return
        }
        setItems((previous) => (append ? [...previous, ...page.items] : page.items))
        setCursor(page.next_cursor)
        setHasMore(Boolean(page.next_cursor))
      } catch (caught) {
        if (requestKey.current !== targetKey) {
          return
        }
        setError(caught instanceof Error ? caught : new Error(String(caught)))
      } finally {
        inFlight.current = false
        setLoading(false)
        setLoadingMore(false)
      }
    },
    // key 变化时 load 也要换新——路径与查询参数都变了
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key, path],
  )

  // 条件变化 → 丢弃旧结果，从头重载
  useEffect(() => {
    if (currentKey === key) {
      return
    }
    setCurrentKey(key)
    requestKey.current = key
    setItems([])
    setCursor(null)
    setHasMore(false)
    void load(key, null, false)
  }, [key, currentKey, load])

  // 首次加载
  useEffect(() => {
    if (!enabled) {
      return
    }
    requestKey.current = key
    void load(key, null, false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, enabled])

  const loadMore = useCallback(() => {
    if (!hasMore || !cursor) {
      return
    }
    void load(key, cursor, true)
  }, [hasMore, cursor, load, key])

  const reset = useCallback(() => {
    setItems([])
    setCursor(null)
    setHasMore(false)
    requestKey.current = key
    void load(key, null, false)
  }, [load, key])

  return { items, hasMore, loadingMore, loading, error, loadMore, reset }
}
