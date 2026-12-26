import { useEffect, useLayoutEffect, useRef } from 'react'
import type { KeyboardEvent } from 'react'
import { formatCharge, formatIntensity, formatMinutes, spectrumTitle } from './spectrumFormat'
import type { SpectrumSummary } from '../types'

export function SpectrumList({ items, total, level, selectedId, onSelect, onStep, onReachStart, onReachEnd }: { items: SpectrumSummary[], total: number, level: number, selectedId?: string, onSelect: (item: SpectrumSummary) => void, onStep: (step: -1 | 1) => void, onReachStart: () => void, onReachEnd: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const anchor = useRef<{ id?: string, height: number }>({ height: 0 })
  const shown = useRef<string>(undefined)
  const selectedIndex = items.findIndex(item => item.id === selectedId)

  useLayoutEffect(() => {
    const element = box.current
    if (!element) return
    const before = anchor.current
    if (before.id && before.id !== items[0]?.id && items.some(item => item.id === before.id)) element.scrollTop += element.scrollHeight - before.height
    anchor.current = { id: items[0]?.id, height: element.scrollHeight }
  }, [items])

  useEffect(() => {
    const element = box.current
    const row = element?.querySelector<HTMLElement>('[aria-selected="true"]')
    if (!element || !row || shown.current === selectedId) return
    shown.current = selectedId
    const start = row.offsetTop
    const end = start + row.offsetHeight
    if (start < element.scrollTop || end > element.scrollTop + element.clientHeight) element.scrollTop = start - element.clientHeight / 2
  }, [items, selectedId])

  const keyDown = (event: KeyboardEvent) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()
    onStep(event.key === 'ArrowDown' ? 1 : -1)
  }

  return <div className="viewer-list" data-level={level}>
    <div className="viewer-list-head" aria-hidden="true"><span>Min</span><span>Scan</span>{level === 1 ? <span>Intensity</span> : <><span>Precursor</span><span>z</span></>}</div>
    <div className="viewer-list-rows" ref={box} role="listbox" aria-label="Scans" tabIndex={0} aria-activedescendant={selectedIndex >= 0 ? `scan-${selectedId}` : undefined} onKeyDown={keyDown} onScroll={event => {
      const element = event.currentTarget
      if (element.scrollTop < 200) onReachStart()
      if (element.scrollHeight - element.scrollTop - element.clientHeight < 300) onReachEnd()
    }}>
      {items.map(item => <div key={item.id} id={`scan-${item.id}`} role="option" aria-selected={item.id === selectedId} aria-label={`${spectrumTitle(item)}, ${formatMinutes(item.rt)} min`} onClick={() => onSelect(item)}>
        <span>{formatMinutes(item.rt)}</span><span>{item.scan_number ?? item.index + 1}</span>
        {level === 1 ? <span>{formatIntensity(item.total_ion_current)}</span> : <><span>{item.precursor_mz?.toFixed(4)}</span><span>{item.precursor_charge ? formatCharge(item.precursor_charge, item.polarity) : ''}</span></>}
      </div>)}
    </div>
    <div className="viewer-list-foot">{total.toLocaleString()} {total === 1 ? 'scan' : 'scans'}</div>
  </div>
}
