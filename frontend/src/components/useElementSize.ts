import { useEffect, useState } from 'react'
import type { RefObject } from 'react'

export function useElementSize(ref: RefObject<Element | null>, initial: { width: number, height: number }, active = true) {
  const [size, setSize] = useState(initial)
  useEffect(() => {
    if (!active || !ref.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(entries => {
      const bounds = entries[0]?.contentRect
      if (!bounds || bounds.width <= 0 || bounds.height <= 0) return
      setSize(current => current.width === bounds.width && current.height === bounds.height ? current : { width: bounds.width, height: bounds.height })
    })
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [active, ref])
  return size
}
