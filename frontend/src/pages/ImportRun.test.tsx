import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryRouter, Link, MemoryRouter, Route, RouterProvider, Routes, useLocation } from 'react-router-dom'
import { api } from '../api/client'
import { ImportRun } from './ImportRun'

vi.mock('../api/remote', () => ({ remoteApi: { list: vi.fn(async () => []) } }))

vi.mock('../api/client', () => ({
  api: {
    experiments: vi.fn(),
    importRun: vi.fn(),
    prepareImport: vi.fn(),
    project: vi.fn()
  }
}))

beforeEach(() => {
  vi.mocked(api.prepareImport).mockResolvedValue({ projectId: 'project-1', experimentId: 'experiment-1' })
  vi.mocked(api.importRun).mockImplementation(async values => ({ id: values.runName, projectId: 'project-1' }))
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('project-context import', () => {
  it('locks the destination project and suggests its existing experiments', async () => {
    vi.mocked(api.project).mockResolvedValue({
      id: 'project-1',
      name: 'Proteomics study',
      runCount: 1,
      sizeBytes: 100,
      updatedAt: '2026-08-21T00:00:00Z',
      metadata: {}
    })
    vi.mocked(api.experiments).mockResolvedValue([
      { id: 'experiment-1', projectId: 'project-1', name: 'Control cohort' }
    ])

    render(<MemoryRouter initialEntries={['/runs/import?project=project-1']}>
      <Routes><Route path="/runs/import" element={<ImportRun />} /></Routes>
    </MemoryRouter>)

    expect(await screen.findByDisplayValue('Proteomics study')).toHaveAttribute('readonly')
    expect(await screen.findByDisplayValue('Control cohort')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Cancel' })).toHaveAttribute('href', '/projects/project-1/runs')
  })
})

function Address() {
  return <span data-testid="address">{useLocation().search}</span>
}

function renderImport() {
  const router = createMemoryRouter([
    { path: '/runs', element: <p>All runs</p> },
    { path: '/runs/import', element: <><Address /><Link to="/runs">Runs</Link><ImportRun /></> }
  ], { initialEntries: ['/runs', '/runs/import'] })
  render(<RouterProvider router={router} />)
  fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'Proteomics' } })
  fireEvent.change(screen.getByLabelText('Experiment'), { target: { value: 'Cohort' } })
  return router
}

function addFiles(...names: string[]) {
  fireEvent.change(screen.getByLabelText('Source files'), {
    target: { files: names.map(name => new File(['data'], name, { lastModified: 1 })) }
  })
}

describe('batch import', () => {
  it('previews names, avoids duplicate selections, and imports every queued file into one destination', async () => {
    renderImport()
    addFiles('sample-one.mzML.gz', 'sample-two.mgf')
    addFiles('sample-one.mzML.gz')
    expect(screen.getByLabelText('Run name 1')).toHaveValue('sample-one')
    expect(screen.getByLabelText('Sample 2')).toHaveValue('sample-two')
    expect(screen.queryByLabelText('Run name 3')).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/^Run names/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rename all' }))
    fireEvent.change(screen.getByLabelText(/^Run names/), { target: { value: 'cohort-{index}-{name}' } })
    fireEvent.change(screen.getByLabelText('Sample for every run'), { target: { value: 'Pooled QC' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(screen.queryByLabelText(/^Run names/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Run name 2')).toHaveValue('cohort-2-sample-two')
    fireEvent.click(screen.getByRole('button', { name: 'Import 2 runs' }))
    expect(await screen.findByText('2 of 2 imported')).toBeInTheDocument()
    expect(api.prepareImport).toHaveBeenCalledTimes(1)
    expect(api.importRun).toHaveBeenCalledTimes(2)
    expect(api.importRun).toHaveBeenNthCalledWith(2, expect.objectContaining({
      runName: 'cohort-2-sample-two', sampleName: 'Pooled QC',
      destination: { projectId: 'project-1', experimentId: 'experiment-1' }
    }))
    expect(screen.getByRole('link', { name: 'View project runs' })).toHaveAttribute('href', '/projects/project-1/runs')
  })

  it('continues after a failure, shows transfer progress, and retries only the failed item with its original key', async () => {
    let rejectFirst: (reason: Error) => void = () => {}
    vi.mocked(api.importRun).mockImplementationOnce(values => {
      values.onProgress?.({ phase: 'Uploading', percent: 37 })
      return new Promise((_resolve, reject) => { rejectFirst = reject })
    })
    renderImport()
    addFiles('one.mgf', 'two.mgf')
    fireEvent.click(screen.getByRole('button', { name: 'Import 2 runs' }))
    expect(await screen.findByText('Uploading 37%')).toBeInTheDocument()
    expect(api.importRun).toHaveBeenCalledTimes(1)
    expect(screen.getByLabelText('Run name 1')).toHaveAttribute('readonly')
    await act(async () => rejectFirst(new Error('Connection lost')))
    expect(await screen.findByText('1 of 2 imported, 1 failed')).toBeInTheDocument()
    expect(screen.getByText('Failed: Connection lost')).toBeInTheDocument()
    const originalKey = vi.mocked(api.importRun).mock.calls[0][0].idempotencyKey
    fireEvent.click(screen.getByRole('button', { name: 'Retry one' }))
    expect(await screen.findByText('2 of 2 imported')).toBeInTheDocument()
    expect(api.importRun).toHaveBeenCalledTimes(3)
    expect(api.importRun).toHaveBeenLastCalledWith(expect.objectContaining({ runName: 'one', idempotencyKey: originalKey }))
    expect(api.prepareImport).toHaveBeenCalledTimes(1)
  })

  it('asks before leaving a running import and carries on when cancelled', async () => {
    let finishFirst: () => void = () => {}
    vi.mocked(api.importRun).mockImplementationOnce(() => new Promise(resolve => { finishFirst = () => resolve({ id: 'one', projectId: 'project-1' }) }))
    const router = renderImport()
    addFiles('one.mgf', 'two.mgf')
    fireEvent.click(screen.getByRole('button', { name: 'Import 2 runs' }))
    await waitFor(() => expect(api.importRun).toHaveBeenCalledTimes(1))
    const unload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(unload)
    expect(unload.defaultPrevented).toBe(true)

    fireEvent.click(screen.getByRole('link', { name: 'Runs' }))
    expect(await screen.findByRole('dialog', { name: 'Leave and stop importing?' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await act(() => router.navigate(-1))
    expect(screen.getByRole('dialog', { name: 'Leave and stop importing?' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await act(async () => finishFirst())
    expect(await screen.findByText('2 of 2 imported')).toBeInTheDocument()
    expect(api.importRun).toHaveBeenCalledTimes(2)
    await act(() => router.navigate(-1))
    expect(screen.getByText('All runs')).toBeInTheDocument()
  })

  it('leaves a running import once confirmed', async () => {
    vi.mocked(api.importRun).mockImplementationOnce(() => new Promise(() => undefined))
    const router = renderImport()
    addFiles('one.mgf')
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 run' }))
    await waitFor(() => expect(api.importRun).toHaveBeenCalledTimes(1))
    await act(() => router.navigate(-1))
    fireEvent.click(screen.getByRole('button', { name: 'Leave page' }))
    expect(await screen.findByText('All runs')).toBeInTheDocument()
  })

  it('queues multiple server paths and removes unwanted items before import', async () => {
    renderImport()
    fireEvent.click(screen.getByRole('button', { name: 'Server folder path' }))
    fireEvent.change(screen.getByLabelText(/Server paths, one per line/), { target: { value: '/imports/one.raw\n/imports/two.d\n/imports/one.raw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add paths' }))
    expect(screen.getByLabelText('Run name 2')).toHaveValue('two')
    fireEvent.click(screen.getByRole('button', { name: 'Remove /imports/one.raw' }))
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 run' }))
    expect(await screen.findByText('1 of 1 imported')).toBeInTheDocument()
    expect(api.importRun).toHaveBeenCalledWith(expect.objectContaining({ sourcePath: '/imports/two.d', file: undefined }))
  })

  it('preserves the editable queue when destination preparation fails', async () => {
    vi.mocked(api.prepareImport).mockRejectedValueOnce(new Error('Project unavailable'))
    renderImport()
    addFiles('one.mgf')
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 run' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Project unavailable')
    expect(api.importRun).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.getByLabelText('Run name 1')).not.toHaveAttribute('readonly'))
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 run' }))
    expect(await screen.findByText('1 of 1 imported')).toBeInTheDocument()
  })

  it('adds dropped files and names a dropped folder that cannot be uploaded', async () => {
    renderImport()
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
    const file = new File(['data'], 'one.mgf', { lastModified: 1 })
    const folder = new File([''], 'sample.d', { lastModified: 1 })
    fireEvent.drop(screen.getByText(/Drop files here/), { dataTransfer: {
      files: [file, folder], types: ['Files'],
      items: [
        { kind: 'file', getAsFile: () => file, webkitGetAsEntry: () => ({ isDirectory: false, name: 'one.mgf' }) },
        { kind: 'file', getAsFile: () => folder, webkitGetAsEntry: () => ({ isDirectory: true, name: 'sample.d' }) }
      ]
    } })
    expect(await screen.findByLabelText('Run name 1')).toHaveValue('one')
    expect(screen.queryByLabelText('Run name 2')).not.toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('sample.d')
    expect(screen.getByRole('button', { name: 'Import 1 run' })).toBeEnabled()
  })

  it('keeps the chosen files and destination while switching to PRIDE and back', async () => {
    renderImport()
    addFiles('one.mgf')
    fireEvent.click(screen.getByRole('button', { name: 'PRIDE' }))
    expect(screen.getByTestId('address')).toHaveTextContent('source=online')
    expect(await screen.findByLabelText('PRIDE accession or project URL')).toBeVisible()
    expect(screen.getByLabelText('Run name 1')).not.toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(screen.getByTestId('address')).not.toHaveTextContent('source=online')
    expect(screen.getByLabelText('Run name 1')).toBeVisible()
    expect(screen.getByLabelText('Project')).toHaveValue('Proteomics')
  })
})
