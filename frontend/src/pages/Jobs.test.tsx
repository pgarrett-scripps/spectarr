import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { Job } from '../types'
import { Jobs } from './Jobs'

vi.mock('../api/client', () => ({ api: { jobPage: vi.fn(), retryJob: vi.fn(), cancelQueuedJob: vi.fn(), retryFailedJobs: vi.fn(), cancelQueuedJobs: vi.fn() } }))
const auth = vi.hoisted(() => ({ user: { role: 'admin' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

const job: Job = { id: 'job-1', kind: 'convert', outputFormat: 'mzML', runId: 'run-1', projectId: 'project-1', runName: 'Alpha run', status: 'failed', progress: 0, detail: '', error: 'Reader could not open source', createdAt: '2026-09-24T12:00:00Z' }
const counts = { active: 4, running: 1, failed: 1, finished: 1200 }

beforeEach(() => {
  auth.user.role = 'admin'
  vi.mocked(api.jobPage).mockResolvedValue({ items: [job], total: 1, counts })
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})
function setup(path = '/jobs') {
  render(<MemoryRouter initialEntries={[path]}><Jobs /></MemoryRouter>)
}

it('shows why a job failed, links to its run and retries it', async () => {
  vi.mocked(api.retryJob).mockResolvedValue(job)
  setup('/jobs?show=failed')
  expect(await screen.findByText('Reader could not open source')).toBeVisible()
  expect(api.jobPage).toHaveBeenCalledWith(expect.objectContaining({ group: 'failed' }))
  expect(screen.getByRole('link', { name: 'Alpha run' })).toHaveAttribute('href', '/projects/project-1/runs/run-1')
  fireEvent.click(screen.getByRole('button', { name: 'Retry Convert to mzML for Alpha run' }))
  await waitFor(() => expect(api.retryJob).toHaveBeenCalledWith('job-1'))
  await waitFor(() => expect(api.jobPage).toHaveBeenCalledTimes(2))
})

it('asks before cancelling every queued job', async () => {
  vi.mocked(api.cancelQueuedJobs).mockResolvedValue({ count: 3 })
  setup('/jobs?show=active')
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel all queued' }))
  expect(api.cancelQueuedJobs).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel 3 queued jobs' }))
  await waitFor(() => expect(api.cancelQueuedJobs).toHaveBeenCalledOnce())
})

it('searches by run name', async () => {
  setup()
  await screen.findByText('Alpha run')
  fireEvent.change(screen.getByRole('textbox', { name: 'Search jobs by run' }), { target: { value: 'beta' } })
  await waitFor(() => expect(api.jobPage).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'beta', offset: 0 })))
})

it('shows a response that takes longer than the refresh interval', async () => {
  vi.useFakeTimers()
  try {
    vi.mocked(api.jobPage).mockImplementation(() => new Promise(resolve => { setTimeout(() => resolve({ items: [job], total: 1, counts }), 20_000) }))
    setup()
    await act(() => vi.advanceTimersByTimeAsync(20_500))
    expect(screen.getByText('Alpha run')).toBeInTheDocument()
    expect(api.jobPage).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(3000))
    expect(api.jobPage).toHaveBeenCalledTimes(2)
  } finally {
    vi.useRealTimers()
  }
})

it('gives viewers no job actions', async () => {
  auth.user.role = 'viewer'
  setup('/jobs?show=failed')
  await screen.findByText('Alpha run')
  expect(screen.queryByRole('button', { name: /Retry/ })).not.toBeInTheDocument()
})

it('does not present a failed request as an empty list', async () => {
  vi.mocked(api.jobPage).mockRejectedValue(new Error('Jobs unavailable'))
  setup()
  expect(await screen.findByRole('alert')).toHaveTextContent('Jobs unavailable')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})
