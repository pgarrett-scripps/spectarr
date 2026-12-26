import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError, api } from '../api/client'
import type { SdrfDocument } from '../types'
import { ProjectMetadata } from './ProjectMetadata'

vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: {
  project: vi.fn(), sdrfTemplates: vi.fn(), submissionPreview: vi.fn(), projectSdrf: vi.fn(), saveProjectSdrf: vi.fn(), validateProjectSdrf: vi.fn(), downloadProjectSdrf: vi.fn(),
  updateProject: vi.fn(), generateProjectSdrf: vi.fn(), importProjectSdrf: vi.fn()
} }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }))
const document: SdrfDocument = {
  id: 'sdrf', projectId: 'p', specificationVersion: '1', templates: [], revision: 1, status: 'draft', createdAt: '', updatedAt: '',
  columns: ['source name', 'characteristics[organism]', 'comment[data file]'],
  rows: [{ position: 0, runId: 'run', values: ['sample', 'human', 'run.raw'] }]
}
beforeEach(() => {
  vi.mocked(api.project).mockResolvedValue({ id: 'p', name: 'Project', runCount: 1, sizeBytes: 0, updatedAt: '', metadata: {} })
  vi.mocked(api.sdrfTemplates).mockResolvedValue([])
  vi.mocked(api.submissionPreview).mockResolvedValue({ projectId: 'p', sourceCount: 1, derivativeCount: 0, totalBytes: 0, sdrfStatus: 'draft', mappedRows: 1, unmappedRows: 0, ready: false })
  vi.mocked(api.projectSdrf).mockResolvedValue(structuredClone(document))
  vi.mocked(api.saveProjectSdrf).mockImplementation(async (_, value) => ({ ...document, ...value, revision: 2 }))
  vi.mocked(api.validateProjectSdrf).mockResolvedValue({ valid: true, engine: 'validator', ontology: false, errorCount: 0, warningCount: 0, messages: [] })
})
afterEach(() => { cleanup()
  vi.restoreAllMocks()
  vi.resetAllMocks() })
function show() {
  const router = createMemoryRouter([
    { path: '/projects', element: <p>All projects</p> },
    { path: '/projects/:projectId/metadata', element: <ProjectMetadata /> }
  ], { initialEntries: ['/projects', '/projects/p/metadata'] })
  render(<RouterProvider router={router} />)
  return router
}
async function setup() {
  const router = show()
  await screen.findByLabelText('Row 1, source name, column 1')
  return router
}

it('saves the complete mapped document before validating edits in the focused editor', async () => {
  await setup()
  expect(screen.getByRole('button', { name: 'Save table' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Row 1, source name, column 1'), { target: { value: 'updated sample' } })
  expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Validate' }))
  await screen.findByText('SDRF validation passed')
  expect(api.saveProjectSdrf).toHaveBeenCalledWith('p', expect.objectContaining({ rows: [{ position: 0, runId: 'run', values: ['updated sample', 'human', 'run.raw'] }] }))
  expect(vi.mocked(api.saveProjectSdrf).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.validateProjectSdrf).mock.invocationCallOrder[0])
})

it('keeps the draft when saving fails and does not validate stale server data', async () => {
  await setup()
  vi.mocked(api.saveProjectSdrf).mockRejectedValue(new Error('Save unavailable'))
  fireEvent.change(screen.getByLabelText('Row 1, source name, column 1'), { target: { value: 'unsaved sample' } })
  fireEvent.click(screen.getByRole('button', { name: 'Validate' }))
  await screen.findByText('Save unavailable')
  expect(api.validateProjectSdrf).not.toHaveBeenCalled()
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('unsaved sample')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save table' })).toBeEnabled())
})

it('saves project details without losing table edits or text typed during the save', async () => {
  await setup()
  let finish: (project: Awaited<ReturnType<typeof api.updateProject>>) => void = () => undefined
  vi.mocked(api.updateProject).mockReturnValue(new Promise(resolve => { finish = resolve }))
  fireEvent.change(screen.getByLabelText('Row 1, source name, column 1'), { target: { value: 'edited sample' } })
  const name = screen.getByLabelText('Project name')
  fireEvent.change(name, { target: { value: 'Renamed' } })
  fireEvent.change(screen.getByLabelText('Keywords, one per line'), { target: { value: 'liver\nplasma' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
  expect(api.updateProject).toHaveBeenCalledWith('p', expect.objectContaining({ name: 'Renamed', metadata: expect.objectContaining({ keywords: ['liver', 'plasma'] }) }))
  fireEvent.change(name, { target: { value: 'Renamed again' } })
  finish({ id: 'p', name: 'Renamed', runCount: 1, sizeBytes: 0, updatedAt: '', metadata: { keywords: ['liver', 'plasma'] } })
  expect(await screen.findByRole('heading', { level: 1, name: 'Renamed' })).toBeInTheDocument()
  expect(name).toHaveValue('Renamed again')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save details' })).toBeEnabled())
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('edited sample')
  expect(api.saveProjectSdrf).not.toHaveBeenCalled()
})

it('keeps commas inside a keyword', async () => {
  await setup()
  vi.mocked(api.updateProject).mockReturnValue(new Promise(() => undefined))
  fireEvent.change(screen.getByLabelText('Keywords, one per line'), { target: { value: 'liver, human\nplasma' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
  expect(api.updateProject).toHaveBeenCalledWith('p', expect.objectContaining({ metadata: expect.objectContaining({ keywords: ['liver, human', 'plasma'] }) }))
})

it.each(['Row 1, source name, column 1', 'Project name'])('asks before going back with unsaved edits in %s', async label => {
  const router = await setup()
  fireEvent.change(screen.getByLabelText(label), { target: { value: 'edited' } })
  await act(() => router.navigate(-1))
  expect(screen.getByRole('dialog', { name: 'Leave without saving?' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByLabelText(label)).toHaveValue('edited')
  await act(() => router.navigate(-1))
  fireEvent.click(screen.getByRole('button', { name: 'Leave page' }))
  expect(await screen.findByText('All projects')).toBeInTheDocument()
})

it('leaves without asking when nothing changed', async () => {
  const router = await setup()
  await act(() => router.navigate(-1))
  expect(screen.getByText('All projects')).toBeInTheDocument()
})

it('asks before replacing an existing sample table', async () => {
  await setup()
  vi.mocked(api.importProjectSdrf).mockRejectedValueOnce(new Error('Not a table')).mockResolvedValueOnce({ ...document, rows: [{ position: 0, values: ['new', 'mouse', 'new.raw'] }] })
  const file = new File(['x'], 'samples.tsv')
  fireEvent.change(screen.getByLabelText('SDRF file'), { target: { files: [file] } })
  expect(screen.getByRole('dialog', { name: 'Replace the sample table?' })).toHaveTextContent('The 1 row in Project will be replaced by samples.tsv.')
  expect(api.importProjectSdrf).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Replace table' }))
  expect(await screen.findByText('Not a table')).toBeInTheDocument()
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('sample')
  fireEvent.click(screen.getByRole('button', { name: 'Replace table' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('new')
})

it('generates the first table without asking', async () => {
  vi.mocked(api.projectSdrf).mockRejectedValue(new ApiError(404, 'Not found'))
  vi.mocked(api.generateProjectSdrf).mockResolvedValue(document)
  show()
  expect(await screen.findByText('No sample table yet')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Validate' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Generate from runs' }))
  expect(await screen.findByLabelText('Row 1, source name, column 1')).toHaveValue('sample')
  expect(screen.getByText('1 row generated')).toBeInTheDocument()
})

it('does not offer to create a table when the existing one could not be loaded', async () => {
  vi.mocked(api.projectSdrf).mockRejectedValueOnce(new ApiError(500, 'Database busy'))
  show()
  expect(await screen.findByText(/Database busy/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Generate from runs' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByLabelText('Row 1, source name, column 1')).toBeInTheDocument()
})

it('lists validation problems, jumps to their cell and keeps the rest after a fix', async () => {
  vi.mocked(api.validateProjectSdrf).mockResolvedValue({ valid: false, engine: 'validator', ontology: false, errorCount: 2, warningCount: 0, messages: [
    { severity: 'error', code: 'a', message: 'Unknown organism', row: 0, column: 1 },
    { severity: 'error', code: 'b', message: 'File missing', row: 0, column: 2 }
  ] })
  await setup()
  fireEvent.click(screen.getByRole('button', { name: 'Validate' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Row 1, organism Unknown organism' }))
  const cell = screen.getByLabelText('Row 1, characteristics[organism], column 2')
  expect(cell).toHaveFocus()
  fireEvent.change(cell, { target: { value: 'homo sapiens' } })
  expect(screen.queryByRole('button', { name: /Unknown organism/ })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Row 1, data file File missing' })).toBeInTheDocument()
  expect(cell).toHaveFocus()
})

it('blocks the package download until the table is valid and saved', async () => {
  await setup()
  expect(screen.getByRole('button', { name: 'Download package' })).toBeDisabled()
  expect(screen.getByText('Validate the sample table')).toBeInTheDocument()
  vi.mocked(api.submissionPreview).mockResolvedValue({ projectId: 'p', sourceCount: 1, derivativeCount: 0, totalBytes: 0, sdrfStatus: 'valid', mappedRows: 1, unmappedRows: 0, ready: true })
  fireEvent.click(screen.getByRole('button', { name: 'Validate' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Download package' })).toBeEnabled())
  fireEvent.change(screen.getByLabelText('Row 1, source name, column 1'), { target: { value: 'later edit' } })
  expect(screen.getByRole('button', { name: 'Download package' })).toBeDisabled()
  expect(screen.getByText('Save your changes')).toBeInTheDocument()
})
