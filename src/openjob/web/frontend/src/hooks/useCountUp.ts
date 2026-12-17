import { useEffect, useRef, useState } from 'react'

/** 数字从旧值滚动到新值（onetake carry：下一个数字从上一个长出来）。
 *  opacity 先行由 CSS 处理；这里只做数值 tween。尊重 prefers-reduced-motion。 */
export function useCountUp(value: number, duration = 400): number {
  const [display, setDisplay] = useState(value)
  const currentRef = useRef(value)
  const rafRef = useRef(0)

  useEffect(() => {
    const from = currentRef.current
    if (from === value) return
    if (typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      currentRef.current = value
      setDisplay(value)
      return
    }
    const start = performance.now()
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration)
      const eased = 1 - Math.pow(1 - t, 3)
      const next = Math.round(from + (value - from) * eased)
      currentRef.current = next
      setDisplay(next)
      if (t < 1) {
        rafRef.current = requestAnimationFrame(tick)
      }
    }
    rafRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(rafRef.current)
  }, [value, duration])

  return display
}
