import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { ExternalInventory } from './ExternalFiles'
import { externalApi, type ExternalEntry } from '../api/external'
import { api } from '../api/client'

vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }))
vi.mock('../api/client', () => ({ api: { project: vi.fn(), experiments: vi.fn(), agents: vi.fn() } }))
vi.mock('../api/external', () => ({ externalApi: { roots: vi.fn(), search: vi.fn(), tasks: vi.fn(), queue: vi.fn(), cancel: vi.fn(), update: vi.fn(), register: vi.fn(), history: vi.fn(), matches: vi.fn(), relocate: vi.fn() } }))
const entry: ExternalEntry = {
  id: 'entry', name: 'sample.mgf', kind: 'file', format: 'MGF', locations: [{
    id: 'loc', root_id: 'root', root_label: 'Research archive', root_path: '/archive', relative_path: 'sample.mgf', status: 'observed', root_status: 'available', enabled: true,
    readiness: 'stable_by_observation', byte_size: 20, revision_id: 'rev', observed_at: '2026-09-25T00:00:00Z', verified_at: '2026-09-25T00:00:00Z', freshness: 'recent', root_freshness: 'recent', agent_freshness: 'recent', host: 'instrument-pc'
  }]
}
beforeEach(() => {
  vi.mocked(api.experiments).mockResolvedValue([{ id: 'experiment', name: 'Study' }] as never)
  vi.mocked(api.project).mockResolvedValue({ id: 'project', name: 'Liver study' } as never)
  vi.mocked(api.agents).mockResolvedValue([])
  vi.mocked(externalApi.roots).mockResolvedValue({ items: [{ id: 'root', agent_id: 'agent', label: 'Research archive', path: '/archive', enabled: true, status: 'available', freshness: 'recent' }] })
  vi.mocked(externalApi.search).mockResolvedValue({ items: [entry], total: 1, next_cursor: null })
  vi.mocked(externalApi.tasks).mockResolvedValue({ items: [] })
  vi.mocked(externalApi.queue).mockResolvedValue({})
})
afterEach(() => { cleanup()
  vi.resetAllMocks()
})
const show = () => render(<MemoryRouter><ExternalInventory projectId="project" /></MemoryRouter>)

it('does not scan on read and pins a selected import revision', async () => {
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'sample.mgf' }))
  expect(externalApi.queue).not.toHaveBeenCalled()
  const dialog = within(screen.getByRole('dialog', { name: 'sample.mgf' }))
  expect(dialog.getByText('instrument-pc')).toBeInTheDocument()
  expect(dialog.getByText('/archive/sample.mgf')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Import into experiment'), { target: { value: 'experiment' } })
  fireEvent.click(screen.getByRole('button', { name: 'Import' }))
  await waitFor(() => expect(externalApi.queue).toHaveBeenCalledWith('root', 'import', { location_id: 'loc', revision_id: 'rev', experiment_id: 'experiment' }))
})

it('shows unavailable roots without claiming their files were deleted', async () => {
  vi.mocked(externalApi.search).mockResolvedValue({ items: [{ ...entry, locations: [{ ...entry.locations[0], root_status: 'unavailable' }] }], total: 1, next_cursor: null })
  show()
  expect(await screen.findByText('Folder not reachable')).toBeInTheDocument()
  expect(screen.queryByText('Missing from folder')).not.toBeInTheDocument()
})

it('requires an explicit scan and disables repeat requests while pending', async () => {
  vi.mocked(externalApi.tasks).mockResolvedValue({ items: [{ id: 'task', kind: 'scan', state: 'pending' }] })
  show()
  const cancel = await screen.findByRole('button', { name: 'Cancel scan of Research archive' })
  expect(screen.getByText('Scan waiting')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Scan Research archive' })).not.toBeInTheDocument()
  fireEvent.click(cancel)
  await waitFor(() => expect(externalApi.cancel).toHaveBeenCalledWith('task'))
})

it('checks the contents before a file can be imported', async () => {
  vi.mocked(externalApi.search).mockResolvedValue({ items: [{ ...entry, locations: [{ ...entry.locations[0], revision_id: null, verified_at: null }] }], total: 1, next_cursor: null })
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'sample.mgf' }))
  expect(screen.queryByRole('button', { name: 'Import' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Check contents' }))
  await waitFor(() => expect(externalApi.queue).toHaveBeenCalledWith('root', 'verify', { location_id: 'loc' }))
})

it('shows a failed scan request on its folder and keeps the list', async () => {
  vi.mocked(externalApi.queue).mockRejectedValue(new Error('Folder is paused'))
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Scan Research archive' }))
  const row = screen.getByText('/archive').closest('tr')
  expect(await screen.findByRole('alert')).toHaveTextContent('Folder is paused')
  expect(row).toContainElement(screen.getByRole('alert'))
  expect(screen.getByRole('button', { name: 'sample.mgf' })).toBeInTheDocument()
})

it('confirms before revalidating a changed folder', async () => {
  vi.mocked(externalApi.roots).mockResolvedValue({ items: [{ id: 'root', agent_id: 'agent', label: 'Research archive', path: '/archive', enabled: true, status: 'unavailable', freshness: 'recent', error: 'Root identity changed' }] })
  vi.mocked(externalApi.update).mockResolvedValue({} as never)
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Revalidate Research archive' }))
  expect(externalApi.update).not.toHaveBeenCalled()
  expect(screen.getByRole('dialog', { name: 'Revalidate Research archive?' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Revalidate folder' }))
  await waitFor(() => expect(externalApi.update).toHaveBeenCalledWith('root', true, true))
})

it('searches after typing pauses and keeps the search field in place', async () => {
  show()
  const search = await screen.findByLabelText('Search files')
  search.focus()
  vi.mocked(externalApi.search).mockResolvedValue({ items: [], total: 0, next_cursor: null })
  fireEvent.change(search, { target: { value: 'missing' } })
  expect(await screen.findByText('No matching files')).toBeInTheDocument()
  expect(externalApi.search).toHaveBeenLastCalledWith('project', 'missing', '')
  expect(screen.getByLabelText('Search files')).toBe(search)
  expect(search).toHaveFocus()
})

it('shows a file list that takes longer than the refresh interval, and lets a search replace it', async () => {
  vi.useFakeTimers()
  try {
    vi.mocked(externalApi.search).mockImplementation((_project, search) => new Promise(resolve => {
      setTimeout(() => resolve({ items: [{ ...entry, name: search || 'sample.mgf' }], total: 1, next_cursor: null }), 7000)
    }))
    show()
    await act(() => vi.advanceTimersByTimeAsync(7500))
    expect(screen.getByRole('button', { name: 'sample.mgf' })).toBeInTheDocument()
    expect(externalApi.search).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(3000))
    expect(externalApi.search).toHaveBeenCalledTimes(2)
    fireEvent.change(screen.getByLabelText('Search files'), { target: { value: 'liver.mgf' } })
    await act(() => vi.advanceTimersByTimeAsync(1000))
    expect(externalApi.search).toHaveBeenLastCalledWith('project', 'liver.mgf', '')
    await act(() => vi.advanceTimersByTimeAsync(7000))
    expect(screen.getByRole('button', { name: 'liver.mgf' })).toBeInTheDocument()
  } finally {
    vi.useRealTimers()
  }
})

it('adds a folder and keeps the form when the server refuses it', async () => {
  vi.mocked(api.agents).mockResolvedValue([{ id: 'agent', name: 'instrument-pc' }] as never)
  vi.mocked(externalApi.register).mockRejectedValueOnce(new Error('Path overlaps another folder')).mockResolvedValueOnce({} as never)
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Add folder' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Add folder' }))
  await dialog.findByRole('option', { name: 'instrument-pc' })
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Archive' } })
  fireEvent.change(dialog.getByLabelText('Computer'), { target: { value: 'agent' } })
  fireEvent.change(dialog.getByLabelText(/^Path on that computer/), { target: { value: '/data' } })
  fireEvent.click(dialog.getByRole('button', { name: 'Add folder' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('Path overlaps another folder')
  expect(dialog.getByLabelText('Name')).toHaveValue('Archive')
  fireEvent.click(dialog.getByRole('button', { name: 'Add folder' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(externalApi.register).toHaveBeenLastCalledWith({ project_id: 'project', agent_id: 'agent', label: 'Archive', path: '/data' })
})

it('reconnects a missing file to the identical file that was found', async () => {
  const lost = { ...entry.locations[0], status: 'not_found' }
  const found = { ...entry.locations[0], id: 'new', relative_path: 'moved/sample.mgf' }
  vi.mocked(externalApi.search).mockResolvedValue({ items: [{ ...entry, locations: [lost] }], total: 1, next_cursor: null })
  vi.mocked(externalApi.matches).mockResolvedValue({ items: [{ ...entry, id: 'other', locations: [found] }] })
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'sample.mgf' }))
  fireEvent.click(screen.getByRole('button', { name: 'Find where it moved' }))
  fireEvent.click(await screen.findByRole('button', { name: 'It moved to Research archive/moved/sample.mgf' }))
  await waitFor(() => expect(externalApi.relocate).toHaveBeenCalledWith(lost, found))
})
