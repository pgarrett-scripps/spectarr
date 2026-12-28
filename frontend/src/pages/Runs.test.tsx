import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { api } from '../api/client'
import type { Run } from '../types'
import { Runs } from './Runs'

vi.mock('../api/client', () => ({
  ApiError: class ApiError extends Error {},
  api: {
    experiments: vi.fn(),
    experimentDeletionPreview: vi.fn(),
    deleteExperiment: vi.fn(),
    projects: vi.fn(),
    assignRuns: vi.fn(),
    project: vi.fn(),
    runs: vi.fn(),
    runPage: vi.fn()
  }
}))

const auth = vi.hoisted(() => ({ user: { id: 'user-1', role: 'viewer' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

const baseRun: Run = {
  id: 'run-1',
  projectId: 'project-1',
  experimentId: 'experiment-1',
  name: 'Alpha run',
  projectName: 'Proteomics study',
  experimentName: 'Control cohort',
  sampleName: 'Sample A',
  instrument: 'Orbitrap',
  acquiredAt: '2026-08-20T00:00:00Z',
  importedAt: '2026-08-21T00:00:00Z',
  status: 'ready',
  sourceFormat: 'RAW',
  sizeBytes: 100,
  metadata: {},
  artifacts: [],
  assignmentStatus: 'assigned'
}

function mockRunPages(runs: Run[]) {
  vi.mocked(api.runPage).mockImplementation(async (values = {}) => {
    const items = runs.filter(run => (!values.experimentId || run.experimentId === values.experimentId)
      && (!values.query || run.name.toLowerCase().includes(values.query.toLowerCase())))
    const offset = values.offset ?? 0
    const limit = values.limit ?? 50
    return {
      items: items.slice(offset, offset + limit), total: items.length,
      nextOffset: offset + limit < items.length ? offset + limit : null,
      experimentCounts: Object.fromEntries(runs.map(run => [run.experimentId, runs.filter(item => item.experimentId === run.experimentId).length])),
      instruments: [...new Set(runs.map(run => run.instrument))],
      methods: [...new Set(runs.flatMap(run => run.acquisitionMethod ?? []))]
    }
  })
}

afterEach(() => {
  cleanup()
  auth.user.role = 'viewer'
  vi.clearAllMocks()
})

describe('instrument and method filters', () => {
  it('offers only filters with a choice and sends the picked value', async () => {
    mockRunPages([
      { ...baseRun, acquisitionMethod: 'DDA' },
      { ...baseRun, id: 'run-2', name: 'Beta run', acquisitionMethod: 'DIA' }
    ])
    render(<MemoryRouter initialEntries={['/runs']}><Routes><Route path="/runs" element={<Runs />} /></Routes></MemoryRouter>)

    fireEvent.change(await screen.findByRole('combobox', { name: 'Method' }), { target: { value: 'DIA' } })

    await waitFor(() => expect(api.runPage).toHaveBeenLastCalledWith(expect.objectContaining({ method: 'DIA' })))
    expect(screen.queryByRole('combobox', { name: 'Instrument' })).toBeNull()
  })
})

describe('project run list', () => {
  it('treats experiments as filters inside the project', async () => {
    vi.mocked(api.project).mockResolvedValue({
      id: 'project-1',
      name: 'Proteomics study',
      description: 'Study',
      runCount: 2,
      sizeBytes: 200,
      updatedAt: '2026-08-21T00:00:00Z',
      metadata: {}
    })
    vi.mocked(api.experiments).mockResolvedValue([
      { id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' },
      { id: 'experiment-2', projectId: 'project-1', name: 'Treatment cohort' }
    ])
    mockRunPages([
      baseRun,
      { ...baseRun, id: 'run-2', experimentId: 'experiment-2', name: 'Beta run', experimentName: 'Treatment cohort' }
    ])

    render(<MemoryRouter initialEntries={['/projects/project-1/runs']}>
      <Routes><Route path="/projects/:projectId/runs" element={<Runs />} /></Routes>
    </MemoryRouter>)

    expect(await screen.findByRole('heading', { name: 'Proteomics study' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Runs' })).toHaveClass('active')
    expect(screen.getByText('Alpha run')).toBeInTheDocument()
    expect(screen.getByText('Beta run')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Import runs' })).not.toBeInTheDocument()

    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Convert all' })).not.toBeInTheDocument()

    fireEvent.change(screen.getByRole('combobox', { name: 'Experiment' }), { target: { value: 'experiment-1' } })

    expect(await screen.findByText('Alpha run')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('Beta run')).not.toBeInTheDocument())
    expect(api.runPage).toHaveBeenLastCalledWith(expect.objectContaining({ experimentId: 'experiment-1', projectId: 'project-1' }))
  })

  it('clears stale experiment links instead of showing a false empty project', async () => {
    vi.mocked(api.project).mockResolvedValue({
      id: 'project-1',
      name: 'Proteomics study',
      runCount: 1,
      sizeBytes: 100,
      updatedAt: '2026-08-21T00:00:00Z',
      metadata: {}
    })
    vi.mocked(api.experiments).mockResolvedValue([{ id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' }])
    mockRunPages([baseRun])

    render(<MemoryRouter initialEntries={['/projects/project-1/runs?experiment=deleted-experiment']}>
      <Routes><Route path="/projects/:projectId/runs" element={<Runs />} /></Routes>
    </MemoryRouter>)

    expect(await screen.findByText('Alpha run')).toBeInTheDocument()
    await waitFor(() => expect(api.runPage).toHaveBeenLastCalledWith(expect.objectContaining({ experimentId: '' })))
    expect(screen.queryByRole('heading', { name: 'No matching runs' })).not.toBeInTheDocument()
  })

  it('offers to clear filters when a project search has no matches', async () => {
    vi.mocked(api.project).mockResolvedValue({
      id: 'project-1',
      name: 'Proteomics study',
      runCount: 1,
      sizeBytes: 100,
      updatedAt: '2026-08-21T00:00:00Z',
      metadata: {}
    })
    vi.mocked(api.experiments).mockResolvedValue([{ id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' }])
    mockRunPages([baseRun])

    render(<MemoryRouter initialEntries={['/projects/project-1/runs?q=missing']}>
      <Routes><Route path="/projects/:projectId/runs" element={<Runs />} /></Routes>
    </MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: 'Clear filters' }))
    expect(await screen.findByText('Alpha run')).toBeInTheDocument()
  })
})

it('pages through runs and resets pagination when filters change', async () => {
  vi.mocked(api.project).mockResolvedValue({ id: 'project-1', name: 'Study', runCount: 102, sizeBytes: 0, updatedAt: '', metadata: {} })
  vi.mocked(api.experiments).mockResolvedValue([{ id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' }])
  mockRunPages(Array.from({ length: 102 }, (_, index) => ({ ...baseRun, id: `run-${index}`, name: `Acquisition ${index}` })))
  render(<MemoryRouter initialEntries={['/projects/project-1/runs']}>
    <Routes><Route path="/projects/:projectId/runs" element={<Runs />} /></Routes>
  </MemoryRouter>)
  expect(await screen.findByText('Acquisition 0')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
  expect(await screen.findByText('Acquisition 50')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
  expect(await screen.findByText('Acquisition 101')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled()
  fireEvent.change(screen.getByRole('textbox', { name: 'Search runs' }), { target: { value: 'Acquisition 0' } })
  expect(await screen.findByText('Acquisition 0')).toBeInTheDocument()
  expect(api.runPage).toHaveBeenLastCalledWith(expect.objectContaining({ query: 'Acquisition 0', offset: 0 }))
})

it('keeps the search field mounted while the next result is loading', async () => {
  vi.mocked(api.project).mockResolvedValue({ id: 'project-1', name: 'Study', runCount: 1, sizeBytes: 0, updatedAt: '', metadata: {} })
  vi.mocked(api.experiments).mockResolvedValue([])
  mockRunPages([baseRun])
  render(<MemoryRouter initialEntries={['/projects/project-1/runs']}>
    <Routes><Route path="/projects/:projectId/runs" element={<Runs />} /></Routes>
  </MemoryRouter>)
  expect(await screen.findByText('Alpha run')).toBeInTheDocument()
  vi.mocked(api.runPage).mockImplementation(() => new Promise(() => {}))
  const field = screen.getByRole('textbox', { name: 'Search runs' })
  field.focus()
  fireEvent.change(field, { target: { value: 'Al' } })
  await waitFor(() => expect(api.runPage).toHaveBeenLastCalledWith(expect.objectContaining({ query: 'Al' })))
  expect(screen.getByText('Alpha run')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Search runs' })).toBe(field)
  expect(field).toHaveFocus()
})

function renderProject(path = '/projects/project-1/runs') {
  vi.mocked(api.project).mockResolvedValue({ id: 'project-1', name: 'Study', runCount: 2, sizeBytes: 0, updatedAt: '', metadata: {} })
  render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/projects/:projectId/runs" element={<Runs />} />
    <Route path="/inbox" element={<Runs inbox />} />
  </Routes></MemoryRouter>)
}

it('does not present a failed request as an empty project', async () => {
  vi.mocked(api.experiments).mockResolvedValue([])
  vi.mocked(api.runPage).mockRejectedValue(new Error('Runs unavailable'))
  renderProject()
  expect(await screen.findByRole('alert')).toHaveTextContent('Runs unavailable')
  expect(screen.queryByRole('heading', { name: 'No runs yet' })).not.toBeInTheDocument()
})

it('moves inbox runs to a project', async () => {
  auth.user.role = 'operator'
  mockRunPages([{ ...baseRun, projectId: undefined, assignmentStatus: 'needs_assignment' } as Run])
  vi.mocked(api.projects).mockResolvedValue([{ id: 'project-1', name: 'Study', runCount: 0, sizeBytes: 0, updatedAt: '', metadata: {} }])
  vi.mocked(api.experiments).mockResolvedValue([{ id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' }])
  vi.mocked(api.assignRuns).mockResolvedValue([])
  renderProject('/inbox')
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Alpha run' }))
  expect(api.runPage).toHaveBeenLastCalledWith(expect.objectContaining({ assignmentStatus: 'needs_assignment' }))
  fireEvent.click(screen.getByRole('button', { name: 'Move' }))
  const dialog = screen.getByRole('dialog', { name: 'Move run' })
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Move run' }))
  await waitFor(() => expect(api.assignRuns).toHaveBeenCalledWith(['run-1'], 'experiment-1'))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
})

it('deletes an experiment only after its name is typed', async () => {
  auth.user.role = 'admin'
  vi.mocked(api.experiments).mockResolvedValue([
    { id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' },
    { id: 'experiment-2', projectId: 'project-1', name: 'Treatment cohort' }
  ])
  vi.mocked(api.experimentDeletionPreview).mockResolvedValue({ experimentId: 'experiment-1', experimentName: 'Control cohort', runCount: 1, sourceCount: 1, derivedCount: 2, logicalBytes: 1000 })
  vi.mocked(api.deleteExperiment).mockResolvedValue(undefined as never)
  mockRunPages([baseRun])
  renderProject('/projects/project-1/runs?experiment=experiment-1')
  fireEvent.click(await screen.findByRole('button', { name: 'Delete experiment' }))
  const dialog = screen.getByRole('dialog', { name: 'Delete Control cohort?' })
  expect(await within(dialog).findByText(/deletes 1 run: 1 original and 2 converted files/)).toBeVisible()
  const confirm = within(dialog).getByRole('button', { name: 'Delete experiment' })
  expect(confirm).toBeDisabled()
  fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Control cohort' } })
  fireEvent.click(confirm)
  await waitFor(() => expect(api.deleteExperiment).toHaveBeenCalledWith('experiment-1', 'Control cohort'))
})
