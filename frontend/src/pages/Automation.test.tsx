import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { AutomationRule, ProcessingProfile } from '../types'
import { Automation } from './Automation'

vi.mock('../api/client', () => ({ api: { automationRules: vi.fn(), processingProfiles: vi.fn(), projects: vi.fn(), instruments: vi.fn(), createAutomationRule: vi.fn(), updateAutomationRule: vi.fn(), updateProcessingProfile: vi.fn(), createProcessingProfile: vi.fn() } }))
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

const advanced = { kind: 'peak_picking', algorithm: 'cwt', ms_levels: [1], signal_to_noise: 2 }
const preset: ProcessingProfile = { id: 'standard', name: 'Standard mzML', enabled: true, system: true, revision: 1, outputFormat: 'mzML', createdAt: '', updatedAt: '', parameters: { filters: [advanced], mzPrecision: 64, intensityPrecision: 32, compression: 'zlib', indexed: true } }
const rule: AutomationRule = { id: 'rule-1', name: 'Default', enabled: true, scope: 'global', generateMzml: true, profileIds: ['standard'], extractMetadata: true, deepQc: false, createdAt: '' }

function setup(rules: AutomationRule[] = []) {
  vi.mocked(api.automationRules).mockResolvedValue(rules)
  vi.mocked(api.processingProfiles).mockResolvedValue([preset])
  vi.mocked(api.projects).mockResolvedValue([])
  vi.mocked(api.instruments).mockResolvedValue([])
  render(<Automation />)
}

async function openNewRule() {
  await waitFor(() => expect(screen.getByRole('button', { name: 'New rule' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'New rule' }))
  return within(screen.getByRole('dialog', { name: 'New rule' }))
}

it('reads a rule as a sentence and switches it off', async () => {
  setup([rule])
  const sentence = await screen.findByText(/All new files/)
  await waitFor(() => expect(sentence).toHaveTextContent('All new files → index spectra, convert to mzML'))
  const toggle = screen.getByRole('switch', { name: 'Default' })
  expect(toggle).toHaveAttribute('aria-checked', 'true')
  expect(toggle).toHaveTextContent('On')
  vi.mocked(api.automationRules).mockResolvedValue([{ ...rule, enabled: false }])
  fireEvent.click(toggle)
  await waitFor(() => expect(toggle).toHaveAttribute('aria-checked', 'false'))
  expect(toggle).toHaveTextContent('Off')
  expect(api.updateAutomationRule).toHaveBeenCalledWith('rule-1', { enabled: false })
})

it('shows why a rule could not be switched', async () => {
  setup([rule])
  vi.mocked(api.updateAutomationRule).mockRejectedValue(new Error('Admin access required'))
  fireEvent.click(await screen.findByRole('switch', { name: 'Default' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Admin access required')
  expect(screen.getByRole('switch', { name: 'Default' })).toHaveAttribute('aria-checked', 'true')
})

it('creates an index-only rule after all presets are cleared', async () => {
  setup()
  const dialog = await openNewRule()
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Index only' } })
  fireEvent.click(dialog.getByRole('checkbox', { name: /Standard mzML/ }))
  fireEvent.click(dialog.getByRole('button', { name: 'Create and run on existing files' }))
  await waitFor(() => expect(api.createAutomationRule).toHaveBeenCalledWith(expect.objectContaining({ name: 'Index only', scope: 'global', extractMetadata: true, deepQc: true, profileIds: [] })))
})

it('refuses a rule that does nothing', async () => {
  setup()
  const dialog = await openNewRule()
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Nothing' } })
  fireEvent.click(dialog.getByRole('checkbox', { name: 'Index spectra' }))
  expect(dialog.queryByRole('checkbox', { name: 'Quality metrics' })).not.toBeInTheDocument()
  fireEvent.click(dialog.getByRole('checkbox', { name: /Standard mzML/ }))
  fireEvent.click(dialog.getByRole('button', { name: 'Create and run on existing files' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('Choose at least one')
  expect(api.createAutomationRule).not.toHaveBeenCalled()
})

it('preserves advanced filters when editing basic preset settings', async () => {
  setup()
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Standard mzML' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Edit Standard mzML' }))
  expect(dialog.getByLabelText('Centroid peaks')).not.toBeChecked()
  fireEvent.change(dialog.getByLabelText('Description'), { target: { value: 'Updated description' } })
  fireEvent.click(dialog.getByRole('button', { name: 'Save preset' }))
  await waitFor(() => expect(api.updateProcessingProfile).toHaveBeenCalledWith('standard', expect.objectContaining({ name: 'Standard mzML', description: 'Updated description', parameters: expect.objectContaining({ filters: [advanced] }) })))
})

it('fixes the conversion settings when a preset is made for a search engine', async () => {
  setup()
  fireEvent.click(await screen.findByRole('button', { name: 'New preset' }))
  const dialog = within(screen.getByRole('dialog', { name: 'New preset' }))
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Casanovo input' } })
  fireEvent.change(dialog.getByLabelText('Made for'), { target: { value: 'casanovo_mgf' } })
  expect(dialog.queryByLabelText('Output format')).not.toBeInTheDocument()
  fireEvent.click(dialog.getByRole('button', { name: 'Save preset' }))
  await waitFor(() => expect(api.createProcessingProfile).toHaveBeenCalledWith(expect.objectContaining({ outputFormat: 'MGF', parameters: { preset: 'casanovo_mgf', filters: [], mzPrecision: 64, intensityPrecision: 32, compression: 'none', indexed: true } })))
})

it('turns a preset off', async () => {
  setup()
  fireEvent.click(await screen.findByRole('switch', { name: 'Standard mzML' }))
  await waitFor(() => expect(api.updateProcessingProfile).toHaveBeenCalledWith('standard', { enabled: false }))
})
