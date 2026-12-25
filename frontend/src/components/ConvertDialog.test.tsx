import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { ProcessingBatchPreview } from '../types'
import { ConvertDialog, type ConvertScope } from './ConvertDialog'

vi.mock('../api/client', () => ({ api: { processingProfiles: vi.fn(), previewProcessingBatch: vi.fn(), createProcessingBatch: vi.fn() } }))

const scope: ConvertScope = { scopeType: 'project', scopeIds: ['project-1'], label: 'All runs in Study' }
const preview: ProcessingBatchPreview = { scopeType: 'project', runCount: 5, targetCount: 5, queueCount: 3, currentCount: 2, staleCount: 0, incompatibleCount: 0, queuedCount: 0 }

beforeEach(() => {
  vi.mocked(api.processingProfiles).mockResolvedValue([
    { id: 'mgf', name: 'Standard MGF', outputFormat: 'MGF', enabled: true },
    { id: 'mzml', name: 'Standard mzML', outputFormat: 'mzML', enabled: true },
    { id: 'old', name: 'Retired', outputFormat: 'mzML', enabled: false }
  ] as never)
  vi.mocked(api.previewProcessingBatch).mockResolvedValue(preview)
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})
function setup(onQueued = vi.fn()) {
  render(<MemoryRouter><ConvertDialog scope={scope} onClose={vi.fn()} onQueued={onQueued} /></MemoryRouter>)
  return onQueued
}

it('counts the work first and then queues exactly that work', async () => {
  vi.mocked(api.createProcessingBatch).mockResolvedValue({ queuedCount: 3 } as never)
  const onQueued = setup()
  expect(await screen.findByText('3 to convert · 2 already converted')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'Standard mzML' })).toBeChecked()
  expect(screen.queryByRole('checkbox', { name: /Retired/ })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Convert 3 files' }))
  expect(await screen.findByText('3 conversions queued.')).toBeVisible()
  expect(api.createProcessingBatch).toHaveBeenCalledWith({ scopeType: 'project', scopeIds: ['project-1'], recipeIds: ['mzml'], mode: 'missing' })
  expect(onQueued).toHaveBeenCalledOnce()
  expect(screen.getByRole('link', { name: 'View jobs' })).toHaveAttribute('href', '/jobs?show=active')
})

it('counts again when files should be converted again', async () => {
  setup()
  await screen.findByRole('button', { name: 'Convert 3 files' })
  vi.mocked(api.previewProcessingBatch).mockResolvedValue({ ...preview, queueCount: 5, currentCount: 0 })
  fireEvent.change(screen.getByRole('combobox', { name: 'Already converted files' }), { target: { value: 'force' } })
  expect(await screen.findByRole('button', { name: 'Convert 5 files' })).toBeEnabled()
  expect(api.previewProcessingBatch).toHaveBeenLastCalledWith(expect.objectContaining({ mode: 'force' }))
})

it('stays cleared and cannot be submitted when no format is chosen', async () => {
  setup()
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Standard mzML' }))
  expect(await screen.findByText('Choose a format')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'Standard mzML' })).not.toBeChecked()
  expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()
})

it('reports a failed count and does not allow converting', async () => {
  vi.mocked(api.previewProcessingBatch).mockRejectedValue(new Error('Project is locked'))
  setup()
  expect(await screen.findByRole('alert')).toHaveTextContent('Project is locked')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled())
})
