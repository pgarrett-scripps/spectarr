import { useMemo, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { formatIntensity, niceTicks } from './spectrumFormat'
import { useElementSize } from './useElementSize'

const left = 58
const right = 16
const top = 14
const bottom = 34

export function SpectrumChromatogram({ points, selectedMinutes, onSelect }: { points: Array<{ time: number, intensity: number }>, selectedMinutes: number | null, onSelect: (minutes: number) => void }) {
  const svg = useRef<SVGSVGElement>(null)
  const [hovered, setHovered] = useState<number | null>(null)
  const { width, height } = useElementSize(svg, { width: 1000, height: 130 })
  const first = points[0].time
  const last = points[points.length - 1].time
  const span = last - first || 1
  const plotWidth = Math.max(1, width - left - right)
  const baseline = height - bottom
  const highest = useMemo(() => points.reduce((value, point) => Math.max(value, point.intensity), 0) || 1, [points])
  const x = (time: number) => left + ((time - first) / span) * plotWidth
  const line = points.map(point => `${x(point.time).toFixed(1)},${(baseline - (point.intensity / highest) * (baseline - top)).toFixed(1)}`).join(' ')
  const minutesAt = (event: MouseEvent<SVGSVGElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect()
    const position = ((event.clientX - bounds.left) / Math.max(bounds.width, 1)) * width
    return first + Math.min(1, Math.max(0, (position - left) / plotWidth)) * span
  }

  return <div className="viewer-chromatogram">
    <svg ref={svg} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Total ion chromatogram" onClick={event => onSelect(minutesAt(event))} onMouseMove={event => setHovered(minutesAt(event))} onMouseLeave={() => setHovered(null)}>
      <polygon className="viewer-area" points={`${x(first)},${baseline} ${line} ${x(last)},${baseline}`} />
      <polyline className="viewer-trace" points={line} />
      {hovered !== null && <g className="viewer-hover-line"><line x1={x(hovered)} x2={x(hovered)} y1={top} y2={baseline} /><text textAnchor={hovered > first + span / 2 ? 'end' : 'start'} x={x(hovered) + (hovered > first + span / 2 ? -5 : 5)} y={top + 9}>{hovered.toFixed(2)} min</text></g>}
      {selectedMinutes !== null && selectedMinutes >= first && selectedMinutes <= last && <line className="viewer-selected-line" x1={x(selectedMinutes)} x2={x(selectedMinutes)} y1={top - 6} y2={baseline} />}
      <line className="viewer-axis" x1={left} x2={width - right} y1={baseline} y2={baseline} />
      <g className="viewer-axis-text">
        {niceTicks(first, last, Math.max(2, Math.floor(plotWidth / 90))).map(tick => <text key={tick} textAnchor="middle" x={x(tick)} y={baseline + 14}>{tick}</text>)}
        <text textAnchor="middle" x={left + plotWidth / 2} y={height - 4}>Retention time (min)</text>
        <text textAnchor="end" x={left - 6} y={top + 4}>{formatIntensity(highest)}</text>
      </g>
    </svg>
  </div>
}
