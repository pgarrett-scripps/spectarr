import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { SpectrumExplorer } from './SpectrumExplorer'
import { SpectrumPlot } from './SpectrumPlot'
import type { Artifact, Job, SpectrumCatalogPage, SpectrumQueryRequest, SpxtacularSpectrum } from '../types'


const artifact: Artifact = {
  id: 'artifact-1',
  name: 'sample.mgf',
  format: 'MGF',
  role: 'source',
  sizeBytes: 120,
  checksum: 'sha256:test',
  status: 'verified'
}

const rawArtifact: Artifact = {
  ...artifact,
  id: 'raw-artifact',
  name: 'sample.raw',
  format: 'RAW'
}

const spectrum: SpxtacularSpectrum = {
  schema: 'spxtacular.spectrum',
  schema_version: 1,
  kind: 'msn_spectrum',
  arrays: {
    mz: [100.0, 150.5, 200.0],
    intensity: [10.0, 50.0, 25.0],
    charge: null,
    im: null,
    iso_score: null
  },
  metadata: {
    spectrum_type: 'centroid',
    denoised: null,
    normalized: null,
    deconvolution: null,
    scan_number: 42,
    ms_level: 2,
    native_id: 'scan=42',
    rt: 90,
    precursors: [{ mz: 500.25, intensity: 100, charge: 2, im: null, iso_score: null, is_monoisotopic: true }]
  }
}

const catalog: SpectrumCatalogPage = {
  schema: 'spectarr.spectrum-catalog',
  schema_version: 2,
  strategy: 'persistent',
  total: 2,
  limit: 12,
  next_cursor: null,
  items: [
    { id: 'entry-42', index: 0, native_id: 'scan=42', scan_number: 42, ms_level: 2, rt: 90, precursor_mz: 500.25, precursor_charge: 2, peak_count: 3, total_ion_current: 85 },
    { id: 'entry-43', index: 1, native_id: 'scan=43', scan_number: 43, ms_level: 2, rt: 96, precursor_mz: 622.31, precursor_charge: 2, peak_count: 4, total_ion_current: 120 }
  ]
}

const queuedCatalogJob: Job = {
  id: 'job-catalog',
  kind: 'extract_metadata',
  runName: 'sample',
  status: 'queued',
  progress: 0,
  detail: 'extract_metadata',
  createdAt: '2026-08-26T00:00:00Z'
}

afterEach(cleanup)

type Props = Parameters<typeof SpectrumExplorer>[0]

function setup(props: Partial<Props> = {}) {
  const loadSpectrum = vi.fn().mockResolvedValue(spectrum)
  const loadQuery = vi.fn().mockResolvedValue(catalog)
  render(<SpectrumExplorer artifacts={[artifact]} loadSpectrum={loadSpectrum} loadQuery={loadQuery} {...props} />)
  return { loadSpectrum, loadQuery }
}

/** Answers queries over `count` MS2 scans the way the server does, all at one time unless `rt` says otherwise. */
function scanServer(count: number, rt: (scan: number) => number = () => 60) {
  const all = Array.from({ length: count }, (_, index) => ({ ...catalog.items[0], id: `scan-${index + 1}`, index, scan_number: index + 1, native_id: `scan=${index + 1}`, rt: rt(index + 1) }))
  return async (_id: string, query: SpectrumQueryRequest): Promise<SpectrumCatalogPage> => {
    const { scanNumberMin = 0, scanNumberMax = Infinity, retentionTimeMin = 0, retentionTimeMax = Infinity, limit = 100 } = query
    const matches = all.filter(item => item.scan_number >= scanNumberMin && item.scan_number <= scanNumberMax && item.rt >= retentionTimeMin && item.rt <= retentionTimeMax)
    if (query.direction === 'desc') matches.reverse()
    const start = Number(query.cursor ?? 0)
    return { ...catalog, items: matches.slice(start, start + limit), total: matches.length, next_cursor: start + limit < matches.length ? String(start + limit) : null }
  }
}

function goTo(scan: number) {
  const field = screen.getByRole('spinbutton', { name: 'Go to scan' })
  fireEvent.change(field, { target: { value: String(scan) } })
  fireEvent.submit(field.closest('form')!)
}

const withPrecursor = (metadata: Partial<SpxtacularSpectrum['metadata']>) => vi.fn().mockResolvedValue({ ...spectrum, metadata: { ...spectrum.metadata, ...metadata } })

describe('SpectrumExplorer', () => {
  it('offers every MS level in the file, with precursor filters above MS1', async () => {
    const { loadQuery } = setup({ artifacts: [rawArtifact], spectrumCounts: { 1: 5, 2: 4, 3: 4 } })
    fireEvent.click(await screen.findByRole('button', { name: 'MS3' }))
    await waitFor(() => expect(loadQuery).toHaveBeenLastCalledWith('raw-artifact', expect.objectContaining({ msLevels: [3] })))
    fireEvent.click(screen.getByRole('button', { name: /filter/i }))
    expect(screen.getByLabelText(/charge/i)).toBeInTheDocument()
  })

  it('keeps plot coordinates and peak inspection aligned when the viewport narrows', () => {
    let resized: ResizeObserverCallback | undefined
    const disconnect = vi.fn()
    vi.stubGlobal('ResizeObserver', vi.fn(function (callback: ResizeObserverCallback) {
      resized = callback
      return { observe: vi.fn(), disconnect }
    }))
    try {
      const { unmount } = render(<SpectrumPlot spectrum={spectrum} />)
      const chart = screen.getByRole('img', { name: 'centroid spectrum' })
      const bounds = { x: 0, y: 0, width: 320, height: 230, top: 0, right: 320, bottom: 230, left: 0, toJSON: () => ({}) }
      vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue(bounds)
      act(() => resized?.([{ contentRect: bounds } as ResizeObserverEntry], {} as ResizeObserver))
      expect(chart).toHaveAttribute('viewBox', '0 0 320 230')
      expect(chart.querySelectorAll('.spectrum-sticks line')).toHaveLength(3)
      fireEvent.pointerMove(chart, { clientX: 180 })
      expect(screen.getByText('m/z 150.50000')).toBeVisible()
      unmount()
      expect(disconnect).toHaveBeenCalledOnce()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('preserves a narrow profile apex while reducing browser plot points', () => {
    const mz = Array.from({ length: 4001 }, (_, index) => index)
    const intensity = mz.map(() => 1)
    intensity[1999] = 1000
    const profile = {
      ...spectrum,
      arrays: { ...spectrum.arrays, mz, intensity },
      metadata: { ...spectrum.metadata, spectrum_type: 'profile' }
    }

    render(<SpectrumPlot spectrum={profile} />)

    const trace = screen.getByRole('img', { name: 'profile spectrum' }).querySelector('polyline')
    expect(trace?.getAttribute('points')).toContain(',18.00')
    expect(trace?.getAttribute('points')?.split(' ').length).toBeLessThanOrEqual(2000)
  })

  it('zooms into a dragged range and resets', () => {
    render(<SpectrumPlot spectrum={spectrum} />)
    const chart = screen.getByRole('img', { name: 'centroid spectrum' })
    vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue({ x: 0, y: 0, width: 820, height: 270, top: 0, right: 820, bottom: 270, left: 0, toJSON: () => ({}) })
    chart.setPointerCapture = vi.fn()
    fireEvent.pointerDown(chart, { clientX: 350 })
    fireEvent.pointerMove(chart, { clientX: 500 })
    fireEvent.pointerUp(chart, { clientX: 500 })
    expect(chart.querySelectorAll('.spectrum-sticks line')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Reset zoom' }))
    expect(chart.querySelectorAll('.spectrum-sticks line')).toHaveLength(3)
  })

  it('opens the first scan of an MGF file and shows its metadata', async () => {
    const { loadSpectrum, loadQuery } = setup()
    await waitFor(() => expect(loadSpectrum).toHaveBeenCalledWith('artifact-1', 'entry-42'))
    expect(loadQuery).toHaveBeenCalledWith('artifact-1', expect.objectContaining({ msLevels: [2] }))
    expect(await screen.findByText('500.2500 (2+)')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'centroid spectrum' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'MS level' })).not.toBeInTheDocument()
  })

  it('renders schema 2 precursor metadata', async () => {
    setup({ loadSpectrum: vi.fn().mockResolvedValue({ ...spectrum, schema_version: 2, metadata: { ...spectrum.metadata, precursors: [{ precursor_mz: 612.3456, intensity: 0, charge: 3, im: 1.1, im_type: 'ook0', is_monoisotopic: null }] } }) })
    expect(await screen.findByText('612.3456 (3+)')).toBeInTheDocument()
  })

  it('writes a negative charge with a minus sign, from the charge or the polarity', async () => {
    const precursor = spectrum.metadata.precursors![0]
    setup({ loadSpectrum: withPrecursor({ precursors: [{ ...precursor, charge: -2 }] }) })
    expect(await screen.findByText('500.2500 (2-)')).toBeInTheDocument()
    cleanup()
    setup({ loadSpectrum: withPrecursor({ polarity: 'negative', precursors: [{ ...precursor, charge: 2 }] }) })
    expect(await screen.findByText('500.2500 (2-)')).toBeInTheDocument()
  })

  it('steps through scans with the buttons, the list and the arrow keys', async () => {
    const { loadSpectrum } = setup()
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-42'))
    expect(screen.getByRole('button', { name: 'Previous scan' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Next scan' }))
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-43'))
    expect(screen.getByRole('button', { name: 'Next scan' })).toBeDisabled()
    fireEvent.keyDown(screen.getByRole('listbox', { name: 'Scans' }), { key: 'ArrowUp' })
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-42'))
    fireEvent.click(screen.getByRole('option', { name: 'Scan 43, 1.60 min' }))
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-43'))
  })

  it('loads the next page when stepping past the last loaded scan', async () => {
    const loadQuery = vi.fn().mockImplementation(async (_id: string, request: SpectrumQueryRequest) => request.cursor
      ? { ...catalog, items: [catalog.items[1]] }
      : { ...catalog, items: [catalog.items[0]], next_cursor: 'more' })
    const { loadSpectrum } = setup({ loadQuery })
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-42'))
    fireEvent.click(screen.getByRole('button', { name: 'Next scan' }))
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-43'))
  })

  it('selects the nearest scan that is left after filtering', async () => {
    const loadQuery = vi.fn().mockImplementation(async (_id: string, request: SpectrumQueryRequest) => request.peakCountMin === 4
      ? { ...catalog, total: 1, items: [catalog.items[1]] }
      : catalog)
    const { loadSpectrum } = setup({ loadQuery })
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-42'))
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Minimum peaks' }), { target: { value: '4' } })
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-43'))
    expect(screen.getByRole('button', { name: 'Filters (1)' })).toBeInTheDocument()
  })

  it('sends time filters in seconds', async () => {
    const { loadQuery } = setup()
    await screen.findByRole('listbox', { name: 'Scans' })
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Time (min) from' }), { target: { value: '1.6' } })
    await waitFor(() => expect(loadQuery).toHaveBeenLastCalledWith('artifact-1', expect.objectContaining({ msLevels: [2], retentionTimeMin: 96 })))
  })

  it('says when a scan number does not exist', async () => {
    const { loadQuery } = setup()
    await screen.findByRole('listbox', { name: 'Scans' })
    loadQuery.mockResolvedValue({ ...catalog, total: 0, items: [] })
    const field = screen.getByRole('spinbutton', { name: 'Go to scan' })
    fireEvent.change(field, { target: { value: '999' } })
    fireEvent.submit(field.closest('form')!)
    expect(await screen.findByRole('alert')).toHaveTextContent('No scan 999 in this file.')
  })

  it('goes to the requested scan when many scans share one time', async () => {
    const { loadSpectrum } = setup({ loadQuery: scanServer(300) })
    await screen.findByRole('listbox', { name: 'Scans' })
    goTo(150)
    await waitFor(() => expect(screen.getByRole('option', { selected: true })).toHaveAccessibleName(/^Scan 150,/))
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'scan-150'))
    const listed = screen.getAllByRole('option').map(option => Number(option.id.replace('scan-scan-', '')))
    expect(listed).toEqual(listed.map((_, index) => listed[0] + index))
    expect(screen.getByText(/300 scans/)).toBeInTheDocument()
  })

  it('counts scans at the starting time once', async () => {
    setup({ loadQuery: scanServer(300), chromatogram: [{ time: 0.5, intensity: 1 }, { time: 1, intensity: 9 }] })
    expect(await screen.findByText(/300 scans/)).toBeInTheDocument()
  })

  it('keeps the scroll position when more scans load and follows a new selection', async () => {
    const sizes = {
      offsetTop: vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (this: HTMLElement) { return this.parentElement ? [...this.parentElement.children].indexOf(this) * 30 : 0 }),
      offsetHeight: vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(30),
      clientHeight: vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(300),
      scrollHeight: vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(function (this: Element) { return this.children.length * 30 })
    }
    try {
      setup({ loadQuery: scanServer(300, scan => scan) })
      const box = await screen.findByRole('listbox', { name: 'Scans' })
      const loaded = screen.getAllByRole('option').length
      box.scrollTop = loaded * 30 - 300
      const position = box.scrollTop
      fireEvent.scroll(box)
      await waitFor(() => expect(screen.getAllByRole('option').length).toBeGreaterThan(loaded))
      expect(box.scrollTop).toBe(position)
      fireEvent.click(screen.getByRole('button', { name: 'Next scan' }))
      await waitFor(() => expect(box.scrollTop).toBeLessThan(300))
    } finally {
      Object.values(sizes).forEach(size => size.mockRestore())
    }
  })

  it('does not add scans of the old list while a filtered list is loading', async () => {
    const server = scanServer(300, scan => scan)
    let answer: () => void = () => undefined
    const loadQuery = vi.fn((id: string, query: SpectrumQueryRequest) => {
      if (query.peakCountMin !== 4) return server(id, query)
      if (query.direction === 'desc') return Promise.resolve({ ...catalog, total: 0, items: [] })
      return new Promise<SpectrumCatalogPage>(resolve => { answer = () => resolve({ ...catalog, total: 1, items: [{ ...catalog.items[0], id: 'filtered' }] }) })
    })
    setup({ loadQuery })
    const box = await screen.findByRole('listbox', { name: 'Scans' })
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Minimum peaks' }), { target: { value: '4' } })
    await waitFor(() => expect(loadQuery).toHaveBeenLastCalledWith('artifact-1', expect.objectContaining({ peakCountMin: 4 })))
    const calls = loadQuery.mock.calls.length
    fireEvent.scroll(box)
    await act(async () => answer())
    expect(loadQuery).toHaveBeenCalledTimes(calls)
    expect(screen.getAllByRole('option').every(option => option.id === 'scan-filtered')).toBe(true)
  })

  it('applies a filter that was just typed when the MS level changes', async () => {
    const { loadQuery } = setup({ artifacts: [rawArtifact], preferredMsLevel: 2 })
    await screen.findByRole('listbox', { name: 'Scans' })
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Minimum peaks' }), { target: { value: '4' } })
    fireEvent.click(screen.getByRole('button', { name: 'MS1' }))
    await waitFor(() => expect(loadQuery).toHaveBeenLastCalledWith('raw-artifact', expect.objectContaining({ msLevels: [1], peakCountMin: 4 })))
  })

  it('ignores a scan lookup that ends after another file was opened', async () => {
    const other = { ...artifact, id: 'artifact-2', name: 'other.mgf' }
    let answer: () => void = () => undefined
    const loadQuery = vi.fn((id: string, query: SpectrumQueryRequest) => query.scanNumberMin === 43 && id === 'artifact-1'
      ? new Promise<SpectrumCatalogPage>(resolve => { answer = () => resolve({ ...catalog, total: 1, items: [catalog.items[1]] }) })
      : Promise.resolve({ ...catalog, items: id === 'artifact-1' ? catalog.items : query.direction === 'desc' ? [] : [{ ...catalog.items[0], id: 'other-42' }] }))
    const { loadSpectrum } = setup({ artifacts: [artifact, other], loadQuery })
    await screen.findByRole('listbox', { name: 'Scans' })
    goTo(43)
    fireEvent.change(screen.getByRole('combobox', { name: 'File' }), { target: { value: 'artifact-2' } })
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-2', 'other-42'))
    const calls = loadQuery.mock.calls.length
    await act(async () => answer())
    expect(loadQuery).toHaveBeenCalledTimes(calls)
    expect(within(screen.getByRole('listbox', { name: 'Scans' })).getByRole('option')).toHaveAttribute('id', 'scan-other-42')
  })

  it('does not show the indexing of one file on another', async () => {
    const other = { ...artifact, id: 'artifact-2', name: 'other.mgf' }
    let answer: (job: Job) => void = () => undefined
    const buildCatalog = vi.fn(() => new Promise<Job>(resolve => { answer = resolve }))
    setup({ artifacts: [artifact, other], loadQuery: vi.fn().mockRejectedValue(new ApiError(409, 'Not indexed')), buildCatalog })
    fireEvent.click(await screen.findByRole('button', { name: 'Index spectra' }))
    fireEvent.change(screen.getByRole('combobox', { name: 'File' }), { target: { value: 'artifact-2' } })
    await screen.findByRole('button', { name: 'Index spectra' })
    await act(async () => answer(queuedCatalogJob))
    expect(screen.queryByText('Indexing spectra')).not.toBeInTheDocument()
  })

  it('ignores an indexing check that ends after another file was opened', async () => {
    const other = { ...artifact, id: 'artifact-2', name: 'other.mgf' }
    let answer: (job: Job) => void = () => undefined
    const loadJob = vi.fn(() => new Promise<Job>(resolve => { answer = resolve }))
    setup({ artifacts: [artifact, other], loadQuery: vi.fn().mockRejectedValue(new ApiError(409, 'Not indexed')), buildCatalog: vi.fn().mockResolvedValue(queuedCatalogJob), loadJob })
    fireEvent.click(await screen.findByRole('button', { name: 'Index spectra' }))
    await waitFor(() => expect(loadJob).toHaveBeenCalled(), { timeout: 4500 })
    fireEvent.change(screen.getByRole('combobox', { name: 'File' }), { target: { value: 'artifact-2' } })
    await screen.findByRole('button', { name: 'Index spectra' })
    await act(async () => answer({ ...queuedCatalogJob, status: 'running', progress: 50 }))
    expect(screen.queryByText(/Indexing spectra/)).not.toBeInTheDocument()
  })

  it('starts at the strongest point of the chromatogram', async () => {
    const { loadSpectrum } = setup({ chromatogram: [{ time: 1.5, intensity: 1 }, { time: 1.6, intensity: 9 }] })
    await waitFor(() => expect(loadSpectrum).toHaveBeenLastCalledWith('artifact-1', 'entry-43'))
    expect(screen.getByRole('img', { name: 'Total ion chromatogram' })).toBeInTheDocument()
  })

  it('leaves out a chromatogram that covers a single moment', async () => {
    setup({ chromatogram: [{ time: 2.08, intensity: 10 }, { time: 2.08, intensity: 30 }] })
    await screen.findAllByRole('option')
    expect(screen.queryByRole('img', { name: 'Total ion chromatogram' })).not.toBeInTheDocument()
  })

  it('uses the preferred MS level and offers only levels the run has', async () => {
    const { loadQuery } = setup({ artifacts: [rawArtifact], preferredMsLevel: 2 })
    await waitFor(() => expect(loadQuery).toHaveBeenCalledWith('raw-artifact', expect.objectContaining({ msLevels: [2] })))
    expect(screen.getByRole('button', { name: 'MS2' })).toHaveAttribute('aria-pressed', 'true')
    cleanup()
    setup({ artifacts: [rawArtifact], spectrumCounts: { '1': 0, '2': 2 } })
    await screen.findByRole('listbox', { name: 'Scans' })
    expect(screen.queryByRole('group', { name: 'MS level' })).not.toBeInTheDocument()
  })

  it('moves to a level the run has once the counts are known', async () => {
    const loadQuery = vi.fn().mockImplementation((_id: string, query: SpectrumQueryRequest) => Promise.resolve(query.msLevels?.includes(2) ? catalog : { ...catalog, items: [], total: 0 }))
    const props = { artifacts: [rawArtifact], loadQuery, loadSpectrum: vi.fn().mockResolvedValue(spectrum) }
    const { rerender } = render(<SpectrumExplorer {...props} />)
    expect(await screen.findByText('No MS1 scans.')).toBeVisible()
    rerender(<SpectrumExplorer {...props} spectrumCounts={{ 2: 2 }} />)
    expect(await screen.findAllByRole('option')).toHaveLength(2)
    expect(screen.queryByText('No MS1 scans.')).not.toBeInTheDocument()
  })

  it('prefers a converted mzML over the RAW original', async () => {
    const mzml = { ...artifact, id: 'mzml-artifact', name: 'sample.mzML', format: 'mzML' as const, role: 'derived' as const }
    const { loadSpectrum } = setup({ artifacts: [rawArtifact, mzml] })
    expect(screen.getByRole('combobox', { name: 'File' })).toHaveValue('mzml-artifact')
    await waitFor(() => expect(loadSpectrum).toHaveBeenCalledWith('mzml-artifact', 'entry-42'))
  })

  it('indexes a file that has no scan list and opens it when done', async () => {
    const loadQuery = vi.fn().mockRejectedValueOnce(new ApiError(409, 'Not indexed')).mockResolvedValue(catalog)
    const buildCatalog = vi.fn().mockResolvedValue(queuedCatalogJob)
    const loadJob = vi.fn().mockResolvedValue({ ...queuedCatalogJob, status: 'complete', progress: 100 })
    setup({ loadQuery, buildCatalog, loadJob })
    fireEvent.click(await screen.findByRole('button', { name: 'Index spectra' }))
    expect(await screen.findByText('Indexing spectra')).toBeInTheDocument()
    expect(await screen.findByRole('listbox', { name: 'Scans' }, { timeout: 4500 })).toBeInTheDocument()
  })

  it('reports why indexing failed and lets the user try again', async () => {
    const loadJob = vi.fn().mockResolvedValue({ ...queuedCatalogJob, status: 'failed', detail: 'Reader could not open this RAW file' })
    setup({ loadQuery: vi.fn().mockRejectedValue(new ApiError(409, 'Not indexed')), buildCatalog: vi.fn().mockResolvedValue(queuedCatalogJob), loadJob })
    fireEvent.click(await screen.findByRole('button', { name: 'Index spectra' }))
    expect(await screen.findByRole('alert', undefined, { timeout: 4500 })).toHaveTextContent('Reader could not open this RAW file')
    expect(screen.getByRole('button', { name: 'Index spectra' })).toBeEnabled()
  })

  it('shows scan and per-peak details when the file has them', async () => {
    setup({ loadSpectrum: vi.fn().mockResolvedValue({
      ...spectrum,
      arrays: { ...spectrum.arrays, charge: [1, -2, 3], im: [0.9, 1.1, 1.3], iso_score: [0.7, 0.8, 0.9] },
      metadata: { ...spectrum.metadata, analyzer: 'orbitrap', activation_type: 'HCD', collision_energy: 28 }
    }) })
    const chart = await screen.findByRole('img', { name: 'centroid spectrum' })
    vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue({ x: 0, y: 0, width: 820, height: 270, top: 0, right: 820, bottom: 270, left: 0, toJSON: () => ({}) })
    fireEvent.pointerMove(chart, { clientX: 410 })
    expect(screen.getByText('orbitrap')).toBeInTheDocument()
    expect(screen.getByText('HCD 28')).toBeInTheDocument()
    expect(screen.getByText('2- charge')).toBeInTheDocument()
    expect(screen.getByText(/1.10000/)).toBeInTheDocument()
    expect(screen.getByText(/0.8000 isotope score/)).toBeInTheDocument()
  })

  it('says when no file can be viewed', () => {
    setup({ artifacts: [{ ...artifact, format: 'Parquet' }] })
    expect(screen.getByText('This run has no file with viewable spectra.')).toBeInTheDocument()
  })
})
