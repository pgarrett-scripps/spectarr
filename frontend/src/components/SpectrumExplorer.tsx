import { ChevronLeft, ChevronRight, LoaderCircle, SlidersHorizontal } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, ApiError } from '../api/client'
import { SpectrumChromatogram } from './SpectrumChromatogram'
import { SpectrumList } from './SpectrumList'
import { SpectrumPlot } from './SpectrumPlot'
import { formatMinutes, precursorLabel, spectrumTitle } from './spectrumFormat'
import type { Artifact, Job, SpectrumQueryRequest, SpectrumSummary, SpxtacularSpectrum } from '../types'

type Level = number
type Target = { seconds: number } | { scan: number, found?: SpectrumSummary }

interface Filters {
  precursorMin: string
  precursorMax: string
  charge: string
  rtMin: string
  rtMax: string
  peaksMin: string
}

interface View {
  artifactId: string
  level: Level
  filters: Filters
  target: Target | null
}

interface ScanList {
  version: number
  items: SpectrumSummary[]
  total: number
  before: SpectrumQueryRequest | null
  after: SpectrumQueryRequest | null
}

interface Props {
  canBuild?: boolean
  artifacts: Artifact[]
  preferredMsLevel?: Level
  spectrumCounts?: Record<string, number>
  chromatogram?: Array<{ time: number, intensity: number }>
  loadQuery?: typeof api.querySpectra
  loadSpectrum?: typeof api.catalogSpectrum
  buildCatalog?: typeof api.extractArtifact
  loadJob?: typeof api.job
}

const supportedFormats = new Set(['RAW', 'mzML', 'MGF', 'MS2', 'MSP'])
const ms2Formats = new Set(['MGF', 'MS2', 'MSP'])
const noFilters: Filters = { precursorMin: '', precursorMax: '', charge: '', rtMin: '', rtMax: '', peaksMin: '' }
const pageSize = 50
const indexPollMilliseconds = 3000

export function SpectrumExplorer(props: Props) {
  const files = useMemo(() => props.artifacts.filter(artifact => artifact.status === 'verified' && supportedFormats.has(artifact.format)), [props.artifacts])
  const first = preferredArtifact(files)
  if (!first) return <div className="viewer-message">This run has no file with viewable spectra.</div>
  return <Viewer {...props} files={files} first={first} />
}

function Viewer({ canBuild = true, files, first, preferredMsLevel, spectrumCounts, chromatogram = [], loadQuery = api.querySpectra, loadSpectrum = api.catalogSpectrum, buildCatalog = api.extractArtifact, loadJob = api.job }: Props & { files: Artifact[], first: Artifact }) {
  const [requested, setView] = useState<View>(() => ({ artifactId: first.id, level: startLevel(first, preferredMsLevel, spectrumCounts), filters: noFilters, target: strongestTime(chromatogram) }))
  const [draft, setDraft] = useState(noFilters)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [list, setList] = useState<ScanList | null>(null)
  const [listError, setListError] = useState<string | null>(null)
  const [needsIndex, setNeedsIndex] = useState(false)
  const [indexJob, setIndexJob] = useState<Job | null>(null)
  const [indexError, setIndexError] = useState<string | null>(null)
  const [selected, setSelected] = useState<SpectrumSummary | null>(null)
  const [spectrum, setSpectrum] = useState<SpxtacularSpectrum | null>(null)
  const [spectrumLoading, setSpectrumLoading] = useState(false)
  const [spectrumError, setSpectrumError] = useState<string | null>(null)
  const [scanMessage, setScanMessage] = useState<string | null>(null)
  const listVersion = useRef(0)
  const extending = useRef(false)
  const filterTimer = useRef<number | undefined>(undefined)
  const file = files.find(candidate => candidate.id === requested.artifactId) ?? first
  const levels = availableLevels(file, spectrumCounts)
  const level = levels.includes(requested.level) ? requested.level : levels[0]
  const view = useMemo(() => requested.level === level ? requested : { ...requested, level }, [requested, level])
  const selectedId = selected?.id
  const openFile = useRef(view.artifactId)

  useEffect(() => {
    const version = ++listVersion.current
    extending.current = false
    loadScans(loadQuery, view).then(value => {
      if (version !== listVersion.current) return
      setList({ ...value, version })
      setNeedsIndex(false)
      setIndexJob(null)
      setListError(null)
      setSelected(current => value.items.find(item => item.id === current?.id) ?? nearestItem(value.items, view.target) ?? current)
    }).catch(reason => {
      if (version !== listVersion.current) return
      if (reason instanceof ApiError && reason.status === 409) setNeedsIndex(true)
      else setListError(messageOf(reason, 'Could not load the scan list.'))
    })
    return () => { listVersion.current += 1 }
  }, [loadQuery, view])

  useEffect(() => {
    if (!needsIndex) return
    let active = true
    const timer = window.setInterval(() => {
      if (!indexJob) {
        setView(current => ({ ...current }))
        return
      }
      loadJob(indexJob.id).then(job => {
        if (!active) return
        if (job.status === 'failed' || job.status === 'cancelled') {
          setIndexJob(null)
          setIndexError(job.detail || 'Indexing failed.')
        } else {
          setIndexJob(job)
          if (job.status === 'complete') setView(current => ({ ...current }))
        }
      }).catch(reason => { if (active) setIndexError(messageOf(reason, 'Could not check indexing progress.')) })
    }, indexPollMilliseconds)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [indexJob, loadJob, needsIndex])

  useEffect(() => {
    if (!selectedId) return
    let active = true
    setSpectrumLoading(true)
    const timer = window.setTimeout(() => {
      loadSpectrum(view.artifactId, selectedId).then(value => {
        if (!active) return
        setSpectrum(value)
        setSpectrumError(null)
      }).catch(reason => {
        if (!active) return
        setSpectrum(null)
        setSpectrumError(messageOf(reason, 'Could not read this spectrum.'))
      }).finally(() => { if (active) setSpectrumLoading(false) })
    }, 60)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [loadSpectrum, selectedId, view.artifactId])

  useEffect(() => () => window.clearTimeout(filterTimer.current), [])

  const extend = useCallback(async (side: 'before' | 'after'): Promise<SpectrumSummary[]> => {
    const request = list?.[side]
    if (!request || extending.current || list.version !== listVersion.current) return []
    const version = list.version
    extending.current = true
    try {
      const page = await loadQuery(view.artifactId, request)
      if (version !== listVersion.current) return []
      const known = new Set(list.items.map(item => item.id))
      const added = page.items.filter(item => !known.has(item.id))
      const next = page.next_cursor ? { ...request, cursor: page.next_cursor } : null
      setList(current => current && (side === 'after'
        ? { ...current, items: [...current.items, ...added], after: next }
        : { ...current, items: [...[...added].reverse(), ...current.items], before: next }))
      return added
    } catch (reason) {
      if (version === listVersion.current) setListError(messageOf(reason, 'Could not load more scans.'))
      return []
    } finally {
      if (version === listVersion.current) extending.current = false
    }
  }, [list, loadQuery, view.artifactId])

  const index = list?.items.findIndex(item => item.id === selectedId) ?? -1
  const hasPrevious = index > 0 || (index === 0 && Boolean(list?.before))
  const hasNext = Boolean(list) && index >= 0 && (index < list!.items.length - 1 || Boolean(list!.after))
  const step = async (direction: -1 | 1) => {
    const neighbour = index < 0 ? undefined : list?.items[index + direction] ?? (await extend(direction === 1 ? 'after' : 'before'))[0]
    if (neighbour) setSelected(neighbour)
  }

  const show = (change: Partial<View>) => {
    window.clearTimeout(filterTimer.current)
    setView(current => ({ ...current, filters: validFilters(draft) ? draft : current.filters, target: targetOf(selected), ...change }))
  }

  const changeFile = (artifactId: string) => {
    const next = files.find(candidate => candidate.id === artifactId) ?? first
    openFile.current = artifactId
    setList(null)
    setSelected(null)
    setSpectrum(null)
    setSpectrumError(null)
    setNeedsIndex(false)
    setIndexJob(null)
    setIndexError(null)
    setListError(null)
    const allowed = availableLevels(next, spectrumCounts)
    show({ artifactId, level: allowed.includes(view.level) ? view.level : allowed[0] })
  }

  const changeFilters = (next: Filters) => {
    setDraft(next)
    window.clearTimeout(filterTimer.current)
    if (validFilters(next)) filterTimer.current = window.setTimeout(() => show({ filters: next }), 300)
  }
  const clearFilters = () => {
    setDraft(noFilters)
    show({ filters: noFilters })
  }

  const selectTime = (minutes: number) => {
    const target = { seconds: minutes * 60 }
    const times = (list?.items ?? []).flatMap(item => item.rt === null ? [] : [item.rt])
    const from = list?.before ? times[0] : -Infinity
    const to = list?.after ? times[times.length - 1] : Infinity
    if (times.length && target.seconds >= from && target.seconds <= to) setSelected(nearestItem(list!.items, target))
    else {
      setSelected(null)
      show({ target })
    }
  }

  const goToScan = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget
    const scan = Number(new FormData(form).get('scan'))
    if (!Number.isInteger(scan) || scan <= 0) return
    setScanMessage(null)
    const { artifactId } = view
    try {
      const found = (await loadQuery(artifactId, { msLevels: levels, scanNumberMin: scan, scanNumberMax: scan, limit: 1 })).items[0]
      if (openFile.current !== artifactId) return
      if (!found) {
        setScanMessage(`No scan ${scan} in this file.`)
        return
      }
      form.reset()
      setDraft(noFilters)
      setSelected(found)
      show({ level: found.ms_level, filters: noFilters, target: { scan, found } })
    } catch (reason) {
      if (openFile.current === artifactId) setScanMessage(messageOf(reason, 'Could not look up that scan.'))
    }
  }

  const startIndex = async () => {
    setIndexError(null)
    const { artifactId } = view
    try {
      const job = await buildCatalog(artifactId, true)
      if (openFile.current === artifactId) setIndexJob(job)
    } catch (reason) {
      if (openFile.current === artifactId) setIndexError(messageOf(reason, 'Could not start indexing.'))
    }
  }

  const filterCount = [view.filters.precursorMin || view.filters.precursorMax, view.filters.charge, view.filters.rtMin || view.filters.rtMax, view.filters.peaksMin].filter(Boolean).length
  const fileSelect = files.length > 1 && <label className="viewer-file"><span>File</span><select value={file.id} onChange={event => changeFile(event.target.value)}>{files.map(candidate => <option value={candidate.id} key={candidate.id}>{candidate.name}</option>)}</select></label>

  if (needsIndex) return <div className="viewer">
    {fileSelect && <div className="viewer-bar">{fileSelect}</div>}
    <div className="viewer-message">
      {indexJob
        ? <p role="status"><LoaderCircle className="spin" size={16} /> Indexing spectra{indexJob.progress > 0 ? ` ${indexJob.progress}%` : ''}</p>
        : <><p>This file's spectra are not indexed yet.</p>{canBuild && <button className="button button-primary" type="button" onClick={() => void startIndex()}>Index spectra</button>}</>}
      {indexError && <p className="viewer-error" role="alert">{indexError}</p>}
    </div>
  </div>

  return <div className="viewer">
    <div className="viewer-bar">
      {levels.length > 1 && <div className="viewer-levels" role="group" aria-label="MS level">{levels.map(level => <button key={level} type="button" onClick={() => show({ level })} aria-pressed={view.level === level}>MS{level}</button>)}</div>}
      <form className="viewer-goto" onSubmit={event => void goToScan(event)}><input name="scan" aria-label="Go to scan" type="number" min="1" placeholder="Go to scan" onChange={() => setScanMessage(null)} /></form>
      <button className="button button-secondary" type="button" onClick={() => setFiltersOpen(open => !open)} aria-expanded={filtersOpen}><SlidersHorizontal size={15} />Filters{filterCount ? ` (${filterCount})` : ''}</button>
      {filterCount > 0 && <button className="button button-ghost" type="button" onClick={clearFilters}>Clear</button>}
      {scanMessage && <span className="viewer-error" role="alert">{scanMessage}</span>}
      {fileSelect}
    </div>
    {filtersOpen && <div className="viewer-filters">
      {view.level > 1 && <Range label="Precursor m/z" min={draft.precursorMin} max={draft.precursorMax} onChange={(precursorMin, precursorMax) => changeFilters({ ...draft, precursorMin, precursorMax })} />}
      {view.level > 1 && <label><span>Charge</span><input value={draft.charge} placeholder="2, 3" onChange={event => changeFilters({ ...draft, charge: event.target.value })} /></label>}
      <Range label="Time (min)" min={draft.rtMin} max={draft.rtMax} onChange={(rtMin, rtMax) => changeFilters({ ...draft, rtMin, rtMax })} />
      <label><span>Minimum peaks</span><input type="number" min="0" value={draft.peaksMin} onChange={event => changeFilters({ ...draft, peaksMin: event.target.value })} /></label>
    </div>}
    {listError && <div className="viewer-error" role="alert">{listError} <button className="button button-ghost" type="button" onClick={() => show({})}>Try again</button></div>}
    {chromatogram.some(point => point.time !== chromatogram[0].time) && <SpectrumChromatogram points={chromatogram} selectedMinutes={selected?.rt === null || selected?.rt === undefined ? null : selected.rt / 60} onSelect={selectTime} />}
    <div className="viewer-body">
      {!list ? <div className="viewer-list viewer-message">{!listError && <LoaderCircle className="spin" size={18} aria-label="Loading scans" />}</div>
        : list.items.length ? <SpectrumList key={list.version} items={list.items} total={list.total} level={view.level} selectedId={selectedId} onSelect={setSelected} onStep={direction => void step(direction)} onReachStart={() => void extend('before')} onReachEnd={() => void extend('after')} />
          : <div className="viewer-list viewer-message"><p>{filterCount ? 'No scans match these filters.' : `No MS${view.level} scans.`}</p>{filterCount > 0 && <button className="button button-secondary" type="button" onClick={clearFilters}>Clear filters</button>}</div>}
      <section className="viewer-spectrum" aria-label="Spectrum" aria-busy={spectrumLoading}>
        {selected && <header>
          <div><strong>{spectrumTitle(selected)}</strong><span>MS{selected.ms_level}</span>{selected.rt !== null && <span>{formatMinutes(selected.rt)} min</span>}{spectrumLoading && <LoaderCircle className="spin" size={14} aria-label="Loading spectrum" />}</div>
          <button className="icon-button" type="button" aria-label="Previous scan" onClick={() => void step(-1)} disabled={!hasPrevious}><ChevronLeft size={17} /></button>
          <button className="icon-button" type="button" aria-label="Next scan" onClick={() => void step(1)} disabled={!hasNext}><ChevronRight size={17} /></button>
        </header>}
        {spectrumError ? <div className="viewer-message" role="alert">{spectrumError}</div>
          : spectrum ? <><SpectrumPlot spectrum={spectrum} /><SpectrumFacts spectrum={spectrum} /></>
            : <div className="viewer-message" />}
      </section>
    </div>
  </div>
}

function Range({ label, min, max, onChange }: { label: string, min: string, max: string, onChange: (min: string, max: string) => void }) {
  const invalid = invalidRange(min, max)
  return <fieldset><legend>{label}</legend>
    <input aria-label={`${label} from`} aria-invalid={invalid} type="number" min="0" step="any" placeholder="From" value={min} onChange={event => onChange(event.target.value, max)} />
    <input aria-label={`${label} to`} aria-invalid={invalid} type="number" min="0" step="any" placeholder="To" value={max} onChange={event => onChange(min, event.target.value)} />
  </fieldset>
}

function SpectrumFacts({ spectrum }: { spectrum: SpxtacularSpectrum }) {
  const { metadata, arrays } = spectrum
  const activation = [metadata.activation_type, metadata.collision_energy].filter(value => value !== null && value !== undefined && value !== '').join(' ')
  const facts: Array<[string, string | null | undefined]> = [
    ['Precursor m/z', precursorLabel(spectrum)],
    ['Isolation', metadata.isolation_mz_range?.map(value => value.toFixed(2)).join('–')],
    ['Activation', activation],
    ['Peaks', arrays.mz.length.toLocaleString()],
    ['Type', metadata.spectrum_type],
    ['Polarity', metadata.polarity],
    ['Analyzer', metadata.analyzer],
    ['Resolution', metadata.resolution?.toLocaleString()],
    ['Injection time', metadata.injection_time === null || metadata.injection_time === undefined ? null : `${metadata.injection_time.toLocaleString(undefined, { maximumFractionDigits: 2 })} ms`],
    ['Ion mobility', metadata.im_range ? `${metadata.im_range.map(value => value.toFixed(4)).join('–')} ${metadata.im_type ?? ''}`.trim() : null]
  ]
  return <dl className="viewer-facts">{facts.flatMap(([label, value]) => value ? [<div key={label}><dt>{label}</dt><dd>{value}</dd></div>] : [])}</dl>
}

async function loadScans(loadQuery: typeof api.querySpectra, view: View): Promise<Omit<ScanList, 'version'>> {
  const base = scanQuery(view)
  if (!view.target) {
    const page = await loadQuery(view.artifactId, base)
    return { items: page.items, total: page.total, before: null, after: page.next_cursor ? { ...base, cursor: page.next_cursor } : null }
  }
  const earlier = narrowed({ ...base, direction: 'desc' }, view.target, 'max')
  const later = narrowed(base, view.target, 'min')
  const [previous, following] = await Promise.all([earlier && loadQuery(view.artifactId, earlier), later && loadQuery(view.artifactId, later)])
  return {
    items: [...[...previous?.items ?? []].reverse(), ...following?.items ?? []],
    total: (previous?.total ?? 0) + (following?.total ?? 0),
    before: earlier && previous?.next_cursor ? { ...earlier, cursor: previous.next_cursor } : null,
    after: later && following?.next_cursor ? { ...later, cursor: following.next_cursor } : null
  }
}

function scanQuery({ level, filters }: View): SpectrumQueryRequest {
  return {
    msLevels: [level],
    ...level > 1 ? {
      precursorMzMin: numeric(filters.precursorMin),
      precursorMzMax: numeric(filters.precursorMax),
      charges: filters.charge.split(/[ ,]+/).flatMap(value => value && Number.isInteger(Number(value)) ? [Number(value)] : [])
    } : {},
    retentionTimeMin: seconds(filters.rtMin),
    retentionTimeMax: seconds(filters.rtMax),
    peakCountMin: numeric(filters.peaksMin),
    sort: 'ordinal',
    direction: 'asc',
    limit: pageSize
  }
}

// The two sides must not overlap: more scans can share one time than fit on a page.
function narrowed(query: SpectrumQueryRequest, target: Target, side: 'min' | 'max'): SpectrumQueryRequest | null {
  if ('scan' in target) {
    if (side === 'min') return { ...query, scanNumberMin: target.scan }
    return target.scan > 0 ? { ...query, scanNumberMax: target.scan - 1 } : null
  }
  const minimum = side === 'min' ? Math.max(query.retentionTimeMin ?? 0, target.seconds) : query.retentionTimeMin
  const maximum = side === 'max' ? Math.min(query.retentionTimeMax ?? Infinity, target.seconds - 1e-6) : query.retentionTimeMax
  return maximum !== undefined && (minimum ?? 0) > maximum ? null : { ...query, retentionTimeMin: minimum, retentionTimeMax: maximum }
}

function targetOf(item: SpectrumSummary | null): Target | null {
  if (!item) return null
  if (item.rt !== null) return { seconds: item.rt }
  return item.scan_number === null ? null : { scan: item.scan_number }
}

function strongestTime(points: Array<{ time: number, intensity: number }>): Target | null {
  if (points.length < 2) return null
  return { seconds: points.reduce((best, point) => point.intensity > best.intensity ? point : best).time * 60 }
}

function nearestItem(items: SpectrumSummary[], target: Target | null): SpectrumSummary | null {
  if (!items.length) return null
  if (!target) return items[0]
  if ('found' in target && target.found) return target.found
  const distance = (item: SpectrumSummary) => 'scan' in target ? Math.abs((item.scan_number ?? Infinity) - target.scan) : Math.abs((item.rt ?? Infinity) - target.seconds)
  return items.reduce((best, item) => distance(item) < distance(best) ? item : best)
}

function preferredArtifact(files: Artifact[]): Artifact | undefined {
  const source = files.find(file => file.role === 'source')
  if (source && source.format !== 'RAW') return source
  return files.find(file => file.format === 'mzML') ?? files.find(file => ms2Formats.has(file.format)) ?? source ?? files[0]
}

function availableLevels(file: Artifact, counts?: Record<string, number>): Level[] {
  if (ms2Formats.has(file.format)) return [2]
  const levels = Object.keys(counts ?? {}).map(Number).filter(level => level > 0 && counts![level] > 0).sort((a, b) => a - b)
  return levels.length ? levels : [1, 2]
}

function startLevel(file: Artifact, preferred?: Level, counts?: Record<string, number>): Level {
  const levels = availableLevels(file, counts)
  return preferred && levels.includes(preferred) ? preferred : levels[0]
}

function numeric(value: string): number | undefined {
  const number = Number(value)
  return value.trim() && Number.isFinite(number) && number >= 0 ? number : undefined
}

function seconds(minutes: string): number | undefined {
  const value = numeric(minutes)
  return value === undefined ? undefined : value * 60
}

function invalidRange(min: string, max: string): boolean {
  const from = numeric(min)
  const to = numeric(max)
  return from !== undefined && to !== undefined && from > to
}

function validFilters(filters: Filters): boolean {
  return !invalidRange(filters.precursorMin, filters.precursorMax) && !invalidRange(filters.rtMin, filters.rtMax)
}

function messageOf(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}
