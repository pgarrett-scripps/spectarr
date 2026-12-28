import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError, api } from '../api/client'
import type { SdrfDocument } from '../types'
import { ProjectMetadata } from './ProjectMetadata'

vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: {
  project: vi.fn(), sdrfTemplates: vi.fn(), submissionPreview: vi.fn(), projectSdrf: vi.fn(), saveProjectSdrf: vi.fn(), validateProjectSdrf: vi.fn(), downloadProjectSdrf: vi.fn(),
  updateProject: vi.fn(), importProjectSdrf: vi.fn(), deleteSdrfImport: vi.fn(), experiments: vi.fn()
} }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }))
const document: SdrfDocument = {
  projectId: 'p', templates: [], status: 'draft', filename: 'project.sdrf.tsv', imports: [],
  columns: ['source name', 'characteristics[organism]', 'comment[data file]'],
  rows: [{ position: 0, runId: 'run', values: ['sample', 'human', 'run.raw'] }]
}
beforeEach(() => {
  vi.mocked(api.project).mockResolvedValue({ id: 'p', name: 'Project', runCount: 1, sizeBytes: 0, updatedAt: '', metadata: {} })
  vi.mocked(api.sdrfTemplates).mockResolvedValue([])
  vi.mocked(api.experiments).mockResolvedValue([])
  vi.mocked(api.submissionPreview).mockResolvedValue({ projectId: 'p', sourceCount: 1, derivativeCount: 0, totalBytes: 0, sdrfStatus: 'draft', mappedRows: 1, unmappedRows: 0, ready: false })
  vi.mocked(api.projectSdrf).mockResolvedValue(structuredClone(document))
  vi.mocked(api.saveProjectSdrf).mockImplementation(async (_, value) => ({ ...document, ...value }))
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
  expect(api.saveProjectSdrf).toHaveBeenCalledWith('p', expect.objectContaining({ rows: [{ position: 0, runId: 'run', values: ['updated sample', 'human', 'run.raw'] }] }), '')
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

it('imports several SDRF files and says what still waits', async () => {
  await setup()
  const imported = { ...structuredClone(document), rows: [{ position: 0, runId: 'run', values: ['liver', 'mouse', 'run.raw'] }], imports: [
    { id: 'i1', filename: 'one.sdrf.tsv', rowCount: 1, matchedRows: 1 }, { id: 'i2', filename: 'two.sdrf.tsv', rowCount: 40, matchedRows: 12 }
  ] }
  vi.mocked(api.importProjectSdrf).mockRejectedValueOnce(new Error('Not a table')).mockResolvedValueOnce({ document: imported, rowCount: 40, matchedRows: 12 })
  vi.mocked(api.deleteSdrfImport).mockResolvedValue(undefined)
  // Unsaved edits are stored first, so an import never loses them.
  fireEvent.change(screen.getByLabelText('Row 1, source name, column 1'), { target: { value: 'edited' } })
  const file = new File(['x'], 'two.sdrf.tsv')
  fireEvent.change(screen.getByLabelText('SDRF file'), { target: { files: [file] } })
  expect(await screen.findByText('Not a table')).toBeInTheDocument()
  expect(api.saveProjectSdrf).toHaveBeenCalledTimes(1)
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('edited')
  fireEvent.change(screen.getByLabelText('SDRF file'), { target: { files: [file] } })
  expect(await screen.findByText('12 of 40 rows matched a file')).toBeInTheDocument()
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('liver')
  expect(screen.getByText('12 of 40 rows matched, 28 waiting for files')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Remove two.sdrf.tsv from the list' }))
  await waitFor(() => expect(screen.queryByText('two.sdrf.tsv')).not.toBeInTheDocument())
  expect(api.deleteSdrfImport).toHaveBeenCalledWith('p', 'i2')
})

it('shows, saves and imports one experiment at a time', async () => {
  vi.mocked(api.experiments).mockResolvedValue([{ id: 'e1', projectId: 'p', name: 'First' }, { id: 'e2', projectId: 'p', name: 'Second' }])
  await setup()
  fireEvent.change(await screen.findByLabelText('Experiment'), { target: { value: 'e2' } })
  await waitFor(() => expect(api.projectSdrf).toHaveBeenLastCalledWith('p', 'e2'))
  fireEvent.change(await screen.findByLabelText('Row 1, source name, column 1'), { target: { value: 'edited' } })
  expect(screen.getByLabelText('Experiment')).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Save table' }))
  await screen.findByText('Sample table saved')
  expect(api.saveProjectSdrf).toHaveBeenCalledWith('p', expect.anything(), 'e2')
})

it('changes every row of a sample and fills a column', async () => {
  vi.mocked(api.projectSdrf).mockResolvedValue({ ...structuredClone(document), rows: [
    { position: 0, runId: 'a', sampleId: 's', values: ['pool', 'human', 'a.raw'] },
    { position: 1, runId: 'b', sampleId: 's', values: ['pool', 'human', 'b.raw'] },
    { position: 2, runId: 'c', values: ['c', 'not available', 'c.raw'] }
  ] })
  await setup()
  const organism = (row: number) => screen.getByLabelText(`Row ${row}, characteristics[organism], column 2`)
  fireEvent.change(organism(1), { target: { value: 'mouse' } })
  expect([1, 2, 3].map(row => (organism(row) as HTMLInputElement).value)).toEqual(['mouse', 'mouse', 'not available'])
  // Filling one found row also changes the other rows of its sample.
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: 'b.raw' } })
  fireEvent.click(screen.getByRole('button', { name: 'Fill' }))
  fireEvent.change(screen.getByLabelText('Value'), { target: { value: 'rat' } })
  fireEvent.submit(screen.getByLabelText('Value'))
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: '' } })
  expect([1, 2, 3].map(row => (organism(row) as HTMLInputElement).value)).toEqual(['rat', 'rat', 'not available'])
  fireEvent.click(screen.getByRole('button', { name: 'Fill' }))
  fireEvent.change(screen.getByLabelText('Value'), { target: { value: 'homo sapiens' } })
  fireEvent.submit(screen.getByLabelText('Value'))
  expect([1, 2, 3].map(row => (organism(row) as HTMLInputElement).value)).toEqual(['homo sapiens', 'homo sapiens', 'homo sapiens'])
  expect(screen.getByLabelText('Row 1, comment[data file], column 3')).toHaveAttribute('readonly')
})

it('has nothing to edit without runs', async () => {
  vi.mocked(api.projectSdrf).mockResolvedValue({ ...structuredClone(document), rows: [] })
  show()
  expect(await screen.findByText('No runs yet')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Validate' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Import SDRF' })).toBeEnabled()
})

it('offers a retry when the table could not be loaded', async () => {
  vi.mocked(api.projectSdrf).mockRejectedValueOnce(new ApiError(500, 'Database busy'))
  show()
  expect(await screen.findByText(/Database busy/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Import SDRF' })).not.toBeInTheDocument()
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
  expect(screen.getByText('Validate the table of all experiments')).toBeInTheDocument()
  vi.mocked(api.submissionPreview).mockResolvedValue({ projectId: 'p', sourceCount: 1, derivativeCount: 0, totalBytes: 0, sdrfStatus: 'valid', mappedRows: 1, unmappedRows: 0, ready: true })
  fireEvent.click(screen.getByRole('button', { name: 'Validate' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Download package' })).toBeEnabled())
  fireEvent.change(screen.getByLabelText('Row 1, source name, column 1'), { target: { value: 'later edit' } })
  expect(screen.getByRole('button', { name: 'Download package' })).toBeDisabled()
  expect(screen.getByText('Save your changes')).toBeInTheDocument()
})
