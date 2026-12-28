import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { Dataset } from '../types'
import { Datasets } from './Datasets'

vi.mock('../api/client', () => ({ api: { datasets: vi.fn(), chooseSdrf: vi.fn(), uploadSdrf: vi.fn(), refreshDataset: vi.fn() } }))
const auth = vi.hoisted(() => ({ user: { id: 'user-1', role: 'operator' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

const dataset: Dataset = {
  id: 'PXD000001', title: 'Public study', url: 'https://www.ebi.ac.uk/pride/archive/projects/PXD000001', runs: 4, described_runs: 3,
  sdrf_choice: 'auto', sdrf_file_id: 'f1', can_look_up: true, checked_at: '2026-12-27T00:00:00', error: null,
  sdrf_files: [{ id: 'f1', filename: 'a.sdrf.tsv', uploaded: false, matched_runs: 3 }, { id: 'f2', filename: 'b.sdrf.tsv', uploaded: false, matched_runs: 1 }]
}
const own: Dataset = { ...dataset, id: 'own', title: null, url: null, can_look_up: false, sdrf_files: [], sdrf_file_id: null, described_runs: 0, checked_at: null }

afterEach(() => {
  cleanup()
  auth.user.role = 'operator'
  vi.clearAllMocks()
})

it('chooses, uploads and refreshes the SDRF file of a dataset', async () => {
  vi.mocked(api.datasets).mockResolvedValue([dataset, own])
  vi.mocked(api.chooseSdrf).mockResolvedValue(dataset)
  vi.mocked(api.refreshDataset).mockRejectedValue(new Error('Not allowed'))
  render(<MemoryRouter><Datasets /></MemoryRouter>)
  expect(await screen.findByRole('link', { name: 'PXD000001' })).toHaveAttribute('href', '/runs?dataset=PXD000001')
  const choice = screen.getByRole('combobox', { name: 'SDRF file for PXD000001' })
  expect(choice).toHaveDisplayValue('Best match: a.sdrf.tsv')
  fireEvent.change(choice, { target: { value: 'f2' } })
  await waitFor(() => expect(api.chooseSdrf).toHaveBeenCalledWith('PXD000001', 'f2'))
  const file = new File(['x'], 'mine.sdrf.tsv')
  await waitFor(() => expect(screen.getByLabelText('Upload SDRF for own')).toBeEnabled())
  fireEvent.change(screen.getByLabelText('Upload SDRF for own'), { target: { files: [file] } })
  await waitFor(() => expect(api.uploadSdrf).toHaveBeenCalledWith('own', file))
  expect(screen.queryByRole('button', { name: 'Check PRIDE again for own' })).not.toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Check PRIDE again for PXD000001' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'Check PRIDE again for PXD000001' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('PXD000001: Not allowed')
})

it('shows viewers the choice without letting them change it', async () => {
  auth.user.role = 'viewer'
  vi.mocked(api.datasets).mockResolvedValue([dataset, { ...dataset, id: 'PXD000002', sdrf_files: [], checked_at: null }])
  render(<MemoryRouter><Datasets /></MemoryRouter>)
  expect(await screen.findByRole('combobox', { name: 'SDRF file for PXD000001' })).toBeDisabled()
  expect(screen.getByText('Checking PRIDE')).toBeVisible()
  expect(screen.queryByLabelText('Upload SDRF for PXD000001')).not.toBeInTheDocument()
})
