import { useMemo, useRef, useState } from 'react'
import type { PointerEvent } from 'react'
import { formatCharge, formatIntensity, niceTicks } from './spectrumFormat'
import { useElementSize } from './useElementSize'
import type { SpxtacularSpectrum } from '../types'

const left = 58
const right = 16
const top = 18
const bottom = 38

export function SpectrumPlot({ spectrum }: { spectrum: SpxtacularSpectrum }) {
  const [hovered, setHovered] = useState<PlotPoint | null>(null)
  const [zoom, setZoom] = useState<[number, number] | null>(null)
  const [drag, setDrag] = useState<[number, number] | null>(null)
  const [shown, setShown] = useState(spectrum)
  if (shown !== spectrum) {
    setShown(spectrum)
    setHovered(null)
    setZoom(null)
    setDrag(null)
  }
  const svg = useRef<SVGSVGElement>(null)
  const all = useMemo(() => sortedPoints(spectrum), [spectrum])
  const measured = useElementSize(svg, { width: 820, height: 270 }, all.length > 0)
  const width = Math.max(240, measured.width)
  const height = Math.max(200, measured.height)
  const profile = spectrum.metadata.spectrum_type === 'profile'
  const points = useMemo(() => reducePoints(zoom ? all.filter(point => point.mz >= zoom[0] && point.mz <= zoom[1]) : all, profile), [all, profile, zoom])
  if (!all.length) return <div className="viewer-message">This spectrum has no peaks.</div>

  const plotWidth = width - left - right
  const baseline = height - bottom
  const plotHeight = baseline - top
  const minMz = zoom?.[0] ?? all[0].mz
  const maxMz = zoom?.[1] ?? all[all.length - 1].mz
  const span = maxMz - minMz || 1
  const maxIntensity = points.reduce((highest, point) => Math.max(highest, point.intensity), 0) || 1
  const x = (mz: number) => left + ((mz - minMz) / span) * plotWidth
  const y = (intensity: number) => baseline - (intensity / maxIntensity) * plotHeight
  const ticks = niceTicks(minMz, maxMz, Math.max(2, Math.floor(plotWidth / 90)))
  const mzAt = (event: PointerEvent<SVGSVGElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect()
    const position = ((event.clientX - bounds.left) / Math.max(bounds.width, 1)) * width
    return minMz + (Math.min(1, Math.max(0, (position - left) / plotWidth))) * span
  }

  const move = (event: PointerEvent<SVGSVGElement>) => {
    const mz = mzAt(event)
    if (drag) setDrag([drag[0], mz])
    else if (points.length) setHovered(nearestPoint(points, mz))
  }
  const release = () => {
    if (!drag) return
    const [from, to] = drag[0] < drag[1] ? drag : [drag[1], drag[0]]
    if (x(to) - x(from) > 6) setZoom([from, to])
    setDrag(null)
  }

  return <div className="viewer-plot">
    <svg ref={svg} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${spectrum.metadata.spectrum_type ?? 'mass'} spectrum`}
      onPointerDown={event => { event.currentTarget.setPointerCapture?.(event.pointerId); setHovered(null); setDrag([mzAt(event), mzAt(event)]) }}
      onPointerMove={move} onPointerUp={release} onPointerCancel={() => setDrag(null)} onPointerLeave={() => setHovered(null)} onDoubleClick={() => setZoom(null)}>
      <g className="viewer-grid">{[0.25, 0.5, 0.75, 1].map(ratio => <line key={ratio} x1={left} x2={width - right} y1={baseline - ratio * plotHeight} y2={baseline - ratio * plotHeight} />)}</g>
      {profile
        ? <polyline className="viewer-trace" points={points.map(point => `${x(point.mz).toFixed(2)},${y(point.intensity).toFixed(2)}`).join(' ')} />
        : <g className="spectrum-sticks">{points.map(point => <line key={point.key} x1={x(point.mz)} x2={x(point.mz)} y1={baseline} y2={y(point.intensity)} />)}</g>}
      <g className="viewer-peak-labels">{peakLabels(points, x, y, profile, width - 20).map(label => <text key={label.key} textAnchor="middle" x={label.x} y={label.y}>{label.text}</text>)}</g>
      {drag && <rect className="viewer-drag" x={Math.min(x(drag[0]), x(drag[1]))} width={Math.abs(x(drag[1]) - x(drag[0]))} y={top} height={plotHeight} />}
      {hovered && <g className="viewer-cursor"><line x1={x(hovered.mz)} x2={x(hovered.mz)} y1={top} y2={baseline} /><circle cx={x(hovered.mz)} cy={y(hovered.intensity)} r="3" /></g>}
      <line className="viewer-axis" x1={left} x2={width - right} y1={baseline} y2={baseline} />
      <g className="viewer-axis-text">
        {ticks.map(tick => <text key={tick} textAnchor="middle" x={x(tick)} y={baseline + 15}>{tick}</text>)}
        <text textAnchor="middle" x={left + plotWidth / 2} y={height - 5}>m/z</text>
        <text textAnchor="end" x={left - 6} y={top + 4}>{formatIntensity(maxIntensity)}</text>
        <text textAnchor="end" x={left - 6} y={baseline + 4}>0</text>
      </g>
    </svg>
    {hovered && <div className="viewer-readout"><strong>m/z {hovered.mz.toFixed(5)}</strong><span>{hovered.intensity.toLocaleString()} intensity</span>{hovered.charge !== undefined && <span>{formatCharge(hovered.charge, spectrum.metadata.polarity)} charge</span>}{hovered.im !== undefined && <span>{hovered.im.toFixed(5)} {spectrum.metadata.im_type ?? 'ion mobility'}</span>}{hovered.isoScore !== undefined && <span>{hovered.isoScore.toFixed(4)} isotope score</span>}</div>}
    {zoom && <button className="viewer-reset" type="button" onClick={() => setZoom(null)}>Reset zoom</button>}
  </div>
}

function peakLabels(points: PlotPoint[], x: (mz: number) => number, y: (intensity: number) => number, profile: boolean, right: number) {
  const placed: Array<{ key: number, x: number, y: number, text: string }> = []
  const candidates = profile ? points.filter((point, index) => point.intensity >= (points[index - 1]?.intensity ?? 0) && point.intensity >= (points[index + 1]?.intensity ?? 0)) : points
  const highest = candidates.reduce((value, point) => Math.max(value, point.intensity), 0)
  for (const point of [...candidates].sort((first, second) => second.intensity - first.intensity).slice(0, 40)) {
    if (placed.length === 8 || point.intensity < highest * 0.05) break
    const label = { key: point.key, x: Math.min(right, x(point.mz)), y: Math.max(12, y(point.intensity) - 5), text: point.mz.toFixed(2) }
    if (placed.every(other => Math.abs(other.x - label.x) > 48)) placed.push(label)
  }
  return placed
}

interface PlotPoint {
  key: number
  mz: number
  intensity: number
  charge?: number
  im?: number
  isoScore?: number
}

function sortedPoints(spectrum: SpxtacularSpectrum): PlotPoint[] {
  const points = spectrum.arrays.mz.flatMap((mz, index) => {
    const intensity = spectrum.arrays.intensity[index]
    return Number.isFinite(mz) && Number.isFinite(intensity) ? [{
      key: index,
      mz,
      intensity,
      charge: finiteValue(spectrum.arrays.charge?.[index]),
      im: finiteValue(spectrum.arrays.im?.[index]),
      isoScore: finiteValue(spectrum.arrays.iso_score?.[index])
    }] : []
  })
  return points.sort((first, second) => first.mz - second.mz)
}

function reducePoints(points: PlotPoint[], profile: boolean): PlotPoint[] {
  if (points.length <= 2000) return points
  if (profile) return decimateProfile(points, 2000)
  return [...points].sort((first, second) => second.intensity - first.intensity).slice(0, 2000).sort((first, second) => first.mz - second.mz)
}

function finiteValue(value: number | undefined): number | undefined {
  return value !== undefined && Number.isFinite(value) ? value : undefined
}

function decimateProfile(points: PlotPoint[], maxPoints: number): PlotPoint[] {
  if (points.length <= maxPoints) return points
  const buckets = Math.max(1, Math.floor((maxPoints - 2) / 2))
  const selected = new Map<number, PlotPoint>([[points[0].key, points[0]], [points.at(-1)!.key, points.at(-1)!]])
  for (let bucket = 0; bucket < buckets; bucket += 1) {
    const start = Math.floor((bucket * points.length) / buckets)
    const end = Math.max(start + 1, Math.floor(((bucket + 1) * points.length) / buckets))
    let minimum = points[start]
    let maximum = points[start]
    for (let position = start + 1; position < end; position += 1) {
      if (points[position].intensity < minimum.intensity) minimum = points[position]
      if (points[position].intensity > maximum.intensity) maximum = points[position]
    }
    selected.set(minimum.key, minimum)
    selected.set(maximum.key, maximum)
  }
  return Array.from(selected.values()).sort((left, right) => left.mz - right.mz)
}

function nearestPoint(points: PlotPoint[], mz: number): PlotPoint {
  let low = 0
  let high = points.length - 1
  while (low < high) {
    const middle = Math.floor((low + high) / 2)
    if (points[middle].mz < mz) low = middle + 1
    else high = middle
  }
  if (low === 0) return points[0]
  const previous = points[low - 1]
  return Math.abs(previous.mz - mz) <= Math.abs(points[low].mz - mz) ? previous : points[low]
}
