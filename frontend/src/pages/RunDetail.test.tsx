import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes, useLocation, Link } from 'react-router-dom'
import { api } from '../api/client'
import type { Job, Run } from '../types'
import { RunDetail } from './RunDetail'

const auth = vi.hoisted(() => ({ user: { role: 'admin' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

vi.mock('../api/client', () => ({
  api: {
    run: vi.fn(), extractArtifact: vi.fn(), retryJob: vi.fn(), artifactAccess: vi.fn()
  },
  downloadArtifact: vi.fn()
}))

vi.mock('../components/SpectrumExplorer', () => ({
  SpectrumExplorer: () => <div>Interactive spectrum content</div>
}))

const run: Run = {
  id: 'run-1',
  projectId: 'project-1',
  experimentId: 'experiment-1',
  name: 'Alpha run',
  projectName: 'Proteomics study',
  experimentName: 'Control cohort',
  dataset: 'PXD000001',
  about: { sample: 'Sample A', tissue: 'liver' },
  given: { tissue: 'liver' },
  values: [
    { column: 'source name', name: 'sample', value: 'Sample A', source: 'published' },
    { column: 'characteristics[organism part]', name: 'tissue', value: 'liver', source: 'given', replaces: 'colon' },
    { column: 'characteristics[age]', value: '8W', source: 'published' }
  ],
  instrument: 'Orbitrap',
  acquiredAt: '2026-08-20T00:00:00Z',
  importedAt: '2026-08-21T00:00:00Z',
  status: 'ready',
  sourceFormat: 'RAW',
  sizeBytes: 100,
  spectraCount: 10,
  ms2Count: 8,
  metadata: {},
  artifacts: [{
    id: 'artifact-1',
    name: 'alpha.raw',
    format: 'RAW',
    role: 'source',
    sizeBytes: 100,
    checksum: 'abc123',
    status: 'verified'
  }],
  assignmentStatus: 'assigned'
}

const queuedIndex: Job = { id: 'job-1', kind: 'extract_metadata', status: 'queued', progress: 0, detail: '', createdAt: '', runName: 'Alpha run' }

afterEach(() => {
  cleanup()
  auth.user.role = 'admin'
  vi.clearAllMocks()
})

function Location() {
  return <div data-testid="location">{useLocation().pathname}</div>
}

function open(path = '/projects/project-1/runs/run-1') {
  render(<MemoryRouter initialEntries={[path]}>
    <Link to="/projects/project-2/runs/run-2">Next run</Link>
    <Routes><Route path="/projects/:projectId/runs/:runId/:tab?" element={<><RunDetail /><Location /></>} /></Routes>
  </MemoryRouter>)
}

describe('run pages', () => {
  it('shows only known facts and names the file they were read from', async () => {
    vi.mocked(api.run).mockResolvedValue({ ...run, instrument: 'Unknown', acquiredAt: undefined, spectraCount: 0, durationMinutes: 0, extraction: {
      id: 'e', status: 'succeeded', extractor: 'test', extractorVersion: '1', schemaVersion: '1', sourceSha256: '',
      warnings: [], spectraByMsLevel: {}, polarities: [], chargeCounts: {}, tic: [], bpc: [], raw: {},
      artifactId: 'converted', artifactName: 'converted.mzML', selectionReason: 'linked_open_format_fallback'
    } })
    open()
    await screen.findByRole('heading', { name: 'Alpha run' })
    expect(screen.getByText('Sample', { selector: 'dt' }).nextElementSibling).toHaveTextContent('Sample ASDRF')
    expect(screen.getByText('Tissue', { selector: 'dt' }).nextElementSibling).toHaveTextContent('liver instead of colonYou')
    expect(screen.getByText('Age')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'PXD000001' })).toHaveAttribute('href', '/runs?dataset=PXD000001')
    expect(screen.queryByText('Instrument', { selector: 'dt' })).not.toBeInTheDocument()
    expect(screen.queryByText('Acquired', { selector: 'dt' })).not.toBeInTheDocument()
    expect(screen.getByText('Spectra', { selector: 'dt' }).nextElementSibling).toHaveTextContent('0')
    expect(screen.getByText('Spectra details come from converted.mzML, not the original.')).toBeVisible()
  })

  it('opens the spectrum viewer as its own section', async () => {
    vi.mocked(api.run).mockResolvedValue(run)
    open('/projects/project-1/runs/run-1/spectra')
    expect(await screen.findByText('Interactive spectrum content')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Spectra' })).toHaveAttribute('aria-current', 'page')
  })

  it('repairs a mismatched project route using the run canonical path', async () => {
    vi.mocked(api.run).mockResolvedValue(run)
    open('/projects/wrong-project/runs/run-1/spectra')
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/projects/project-1/runs/run-1/spectra'))
  })

  it.each([['unknown', '/projects/project-1/runs/run-1'], ['processing', '/projects/project-1/runs/run-1/files'], ['provenance', '/projects/project-1/runs/run-1/files']])('redirects %s to a section that exists', async (tab, target) => {
    vi.mocked(api.run).mockResolvedValue(run)
    open(`/projects/project-1/runs/run-1/${tab}`)
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe(target))
  })

  it('reaches the requested run when navigating directly between runs', async () => {
    vi.mocked(api.run).mockImplementation(async id => id === 'run-2' ? { ...run, id: 'run-2', projectId: 'project-2', name: 'Beta run' } : run)
    open()
    await screen.findByRole('heading', { name: 'Alpha run' })
    fireEvent.click(screen.getByText('Next run'))
    expect(await screen.findByRole('heading', { name: 'Beta run' })).toBeVisible()
  })
})

describe('run files', () => {
  const files = '/projects/project-1/runs/run-1/files'

  it('does not offer downloads for directory bundles', async () => {
    vi.mocked(api.run).mockResolvedValue({ ...run, artifacts: [{ ...run.artifacts[0], isDirectory: true }] })
    open(files)
    expect(await screen.findByRole('button', { name: 'alpha.raw' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Download alpha.raw' })).not.toBeInTheDocument()
  })

  it('looks up where a file is stored only when it is opened', async () => {
    vi.mocked(api.run).mockResolvedValue(run)
    vi.mocked(api.artifactAccess).mockResolvedValue({ availability: 'available', is_directory: false, server_path: '/data/alpha.raw', sha256: 'abc123' } as never)
    open(files)
    const toggle = await screen.findByRole('button', { name: 'alpha.raw' })
    expect(api.artifactAccess).not.toHaveBeenCalled()
    fireEvent.click(toggle)
    expect(await screen.findByText('/data/alpha.raw')).toBeVisible()
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
  })

  it('indexes spectra, follows the job and stops checking when it ends', async () => {
    vi.mocked(api.run).mockResolvedValue(run)
    vi.mocked(api.extractArtifact).mockResolvedValue(queuedIndex)
    open(files)
    const start = await screen.findByRole('button', { name: 'Index spectra' })
    vi.useFakeTimers()
    try {
      vi.mocked(api.run).mockResolvedValue({ ...run, processingJobs: [queuedIndex] })
      await act(async () => fireEvent.click(start))
      expect(api.extractArtifact).toHaveBeenCalledWith('artifact-1', false)
      expect(screen.getByRole('button', { name: 'Indexing' })).toBeDisabled()
      vi.mocked(api.run).mockResolvedValue({ ...run, name: 'Updated run', processingJobs: [{ ...queuedIndex, status: 'complete' }] })
      await act(async () => vi.advanceTimersByTimeAsync(3000))
      expect(screen.getByRole('heading', { name: 'Updated run' })).toBeVisible()
      const calls = vi.mocked(api.run).mock.calls.length
      await act(async () => vi.advanceTimersByTimeAsync(12000))
      expect(api.run).toHaveBeenCalledTimes(calls)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows running and failed jobs and retries a failure', async () => {
    vi.mocked(api.run).mockResolvedValue({ ...run, status: 'processing', processingJobs: [
      { ...queuedIndex, id: 'convert', kind: 'convert', outputFormat: 'mzML', status: 'running', progress: 42 },
      { ...queuedIndex, id: 'extract', status: 'failed', detail: 'Reader could not open source' },
      { ...queuedIndex, id: 'old', status: 'complete' }
    ] })
    vi.mocked(api.retryJob).mockResolvedValue(queuedIndex)
    open(files)
    const jobs = await screen.findByRole('list', { name: 'Jobs' })
    expect(within(jobs).getAllByRole('listitem')).toHaveLength(2)
    expect(within(jobs).getByText('Reader could not open source')).toBeVisible()
    fireEvent.click(within(jobs).getByRole('button', { name: 'Retry Index spectra' }))
    await waitFor(() => expect(api.retryJob).toHaveBeenCalledWith('extract'))
  })

  it('offers nothing to do with a deleted source', async () => {
    vi.mocked(api.run).mockResolvedValue({ ...run, artifacts: [{ ...run.artifacts[0], status: 'purged' }] })
    open(files)
    expect(await screen.findByText('Deleted')).toBeVisible()
    for (const name of ['Index spectra', 'Convert', 'Download alpha.raw']) expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
  })

  it('lets viewers download but not process', async () => {
    auth.user.role = 'viewer'
    vi.mocked(api.run).mockResolvedValue(run)
    open(files)
    expect(await screen.findByRole('button', { name: 'Download alpha.raw' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Convert' })).not.toBeInTheDocument()
  })
})
