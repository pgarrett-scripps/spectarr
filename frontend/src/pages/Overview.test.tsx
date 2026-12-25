import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { OverviewData } from '../types'
import { Overview } from './Overview'

vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { overview: vi.fn() } }))
const auth = vi.hoisted(() => ({ user: { role: 'admin' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))
const data: OverviewData = {
  runs: [], projects: [], storage: [],
  jobs: [{ id: 'job', kind: 'extract_metadata', runName: 'Sample 01', status: 'queued', progress: 0, detail: 'extract_metadata', createdAt: '2026-09-24T12:00:00Z' }],
  health: { api: 'online', workers: 0, queueDepth: 23, version: '0.3.0' },
  stats: { runs: 10, artifacts: 14, formatCounts: {} },
  attention: { failedJobs: 0, unassignedRuns: 0 }
}
beforeEach(() => {
  auth.user.role = 'admin'
  vi.mocked(api.overview).mockResolvedValue(data)
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})
function setup() {
  render(<MemoryRouter><Overview /></MemoryRouter>)
}

it('shows a loading state before counts and uses the whole queue instead of the recent jobs sample', async () => {
  setup()
  expect(screen.getByRole('status')).toHaveTextContent('Loading overview')
  expect(await screen.findByRole('link', { name: /^23\s*Active jobs$/ })).toHaveAttribute('href', '/jobs?show=active')
  expect(screen.getByRole('link', { name: /^10\s*Runs$/ })).toHaveAttribute('href', '/runs')
  expect(screen.getByRole('link', { name: 'Import runs' })).toHaveAttribute('href', '/runs/import')
  expect(screen.queryByRole('list', { name: 'Needs attention' })).not.toBeInTheDocument()
})

it('links straight to failed jobs and runs without a project', async () => {
  vi.mocked(api.overview).mockResolvedValue({ ...data, attention: { failedJobs: 2, unassignedRuns: 1 } })
  setup()
  expect(await screen.findByRole('link', { name: /^2\s*failed jobs$/ })).toHaveAttribute('href', '/jobs?show=failed')
  expect(screen.getByRole('link', { name: /^1\s*run needs a project$/ })).toHaveAttribute('href', '/inbox')
})

it('hides import from viewers', async () => {
  auth.user.role = 'viewer'
  setup()
  await screen.findByRole('heading', { name: 'No runs yet' })
  expect(screen.queryByRole('link', { name: 'Import runs' })).not.toBeInTheDocument()
})

it('does not present a failed request as an empty library and supports retry', async () => {
  vi.mocked(api.overview).mockRejectedValueOnce(new Error('Server unavailable'))
  setup()
  expect(await screen.findByRole('alert')).toHaveTextContent('Server unavailable')
  expect(screen.queryByRole('heading', { name: 'No runs yet' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await screen.findByRole('link', { name: /^10\s*Runs$/ })
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
