import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { StorageLocation } from '../types'
import { Storage } from './Storage'

vi.mock('../api/client', () => ({ api: { storage: vi.fn(), previewStorageReclaim: vi.fn(), reclaimStorage: vi.fn() } }))
const auth = vi.hoisted(() => ({ user: { role: 'admin' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

const drive: StorageLocation = {
  id: 'library', name: 'Library', path: '/data/storage', kind: 'filesystem', status: 'healthy', artifactCount: 3,
  usedBytes: 200e9, capacityBytes: 20e12, freeBytes: 5e12,
  projects: [
    { projectId: 'project-1', name: 'Study', fileCount: 3, originalBytes: 150e9, generatedBytes: 50e9 },
    { projectId: 'project-2', name: 'Originals only', fileCount: 1, originalBytes: 1e9, generatedBytes: 0 }
  ]
}

beforeEach(() => {
  auth.user.role = 'admin'
  vi.mocked(api.storage).mockResolvedValue([drive])
  vi.mocked(api.previewStorageReclaim).mockResolvedValue({ artifactCount: 2, reclaimableBytes: 50e9, formatCounts: { mzml: 1, mgf: 1 }, blockedCount: 0 })
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})
function setup() {
  render(<MemoryRouter><Storage /></MemoryRouter>)
}

it('separates Spectarr from everything else on the drive', async () => {
  setup()
  const usage = await screen.findByRole('region', { name: 'Drive usage' })
  expect(usage).toHaveTextContent('5 TB free of 20 TB')
  expect(within(usage).getByText('Spectarr').nextElementSibling).toHaveTextContent('200 GB')
  expect(within(usage).getByText('Everything else on this drive').nextElementSibling).toHaveTextContent('14.8 TB')
})

it('deletes only the chosen converted formats', async () => {
  vi.mocked(api.reclaimStorage).mockResolvedValue(undefined as never)
  setup()
  expect(await screen.findByRole('link', { name: 'Study' })).toHaveAttribute('href', '/projects/project-1/runs')
  expect(screen.queryByRole('button', { name: 'Delete converted files in Originals only' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Delete converted files in Study' }))
  const dialog = screen.getByRole('dialog', { name: 'Delete converted files' })
  expect(within(dialog).getByText('Study. Originals are kept.')).toBeVisible()
  vi.mocked(api.previewStorageReclaim).mockResolvedValue({ artifactCount: 1, reclaimableBytes: 40e9, formatCounts: { mzml: 1 }, blockedCount: 0 })
  fireEvent.click(await within(dialog).findByRole('checkbox', { name: 'MGF (1)' }))
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Delete 1 file (40 GB)' }))
  await waitFor(() => expect(api.reclaimStorage).toHaveBeenCalledWith({ projectId: 'project-1', formats: ['mzML', 'MS2', 'mzXML'] }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(api.storage).toHaveBeenCalledTimes(2)
})

it('lets viewers look without deleting', async () => {
  auth.user.role = 'viewer'
  setup()
  await screen.findByRole('link', { name: 'Study' })
  expect(screen.queryByRole('button', { name: /Delete converted/ })).not.toBeInTheDocument()
})
