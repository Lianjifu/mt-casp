/**
 * 墙上时钟。
 *
 * **时长得自己走**——不然"已运行 12 分"永远停在页面打开的那一刻，
 * 用户看着它不动就不会再相信这个数字。
 */
import { useEffect, useState } from 'react'

export function useNow(intervalMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs)
    return () => window.clearInterval(timer)
  }, [intervalMs])
  return now
}
