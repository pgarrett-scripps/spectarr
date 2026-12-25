import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { Experiment, InstrumentAgent, Project } from '../types'
import { Agents } from './Agents'

vi.mock('../api/client', () => ({ api: { agents: vi.fn(), projects: vi.fn(), experiments: vi.fn(), registerAgent: vi.fn(), updateAgentDestination: vi.fn(), updateAgentEnabled: vi.fn(), rotateAgentToken: vi.fn() } }))

const agent: InstrumentAgent = { id: 'agent-1', name: 'Orbitrap PC', enabled: true, status: 'online', platform: 'Windows', version: '1', watchPaths: [], backlog: 3, lastSeenAt: new Date().toISOString(), createdAt: '', destinationMode: 'inbox' }
const projects = [{ id: 'system', name: 'Inbox project', systemKey: 'inbox' }, { id: 'p1', name: 'Alpha' }, { id: 'p2', name: 'Beta' }] as Project[]
const experiments: Experiment[] = [{ id: 'e1', projectId: 'p1', name: 'Pilot' }, { id: 'e2', projectId: 'p2', name: 'Main' }]
const row = async () => within((await screen.findByText('Orbitrap PC')).closest('tr')!)

beforeEach(() => {
  vi.mocked(api.agents).mockResolvedValue([agent])
  vi.mocked(api.projects).mockResolvedValue(projects)
  vi.mocked(api.experiments).mockResolvedValue(experiments)
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('has one add button when there are no instrument PCs', async () => {
  vi.mocked(api.agents).mockResolvedValue([])
  render(<Agents />)
  expect(await screen.findByText('No instrument PCs')).toBeVisible()
  expect(screen.getAllByRole('button', { name: 'Add instrument PC' })).toHaveLength(1)
})

it('shows status, destination, waiting files and the last error', async () => {
  vi.mocked(api.agents).mockResolvedValue([{ ...agent, status: 'degraded', lastError: 'Disk full', destinationMode: 'direct', destinationExperimentId: 'e2' }])
  render(<Agents />)
  const cells = await row()
  expect(await cells.findByText('Beta · Main')).toBeVisible()
  expect(cells.getByText('Has a problem')).toBeVisible()
  expect(cells.getByText('Disk full')).toBeVisible()
  expect(cells.getByText('3')).toBeVisible()
})

it('adds an instrument PC for an experiment and shows both settings once', async () => {
  vi.mocked(api.registerAgent).mockResolvedValue({ agent: { ...agent, id: 'new-id' }, token: 'new-token' })
  render(<Agents />)
  await row()
  fireEvent.click(screen.getByRole('button', { name: 'Add instrument PC' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Add instrument PC' }))
  fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'timsTOF' } })
  fireEvent.change(dialog.getByLabelText('Send new files to'), { target: { value: 'direct' } })
  expect(dialog.queryByRole('option', { name: 'Inbox project' })).not.toBeInTheDocument()
  fireEvent.change(dialog.getByLabelText('Project'), { target: { value: 'p2' } })
  expect(dialog.getByLabelText('Experiment')).toHaveValue('e2')
  fireEvent.click(dialog.getByRole('button', { name: 'Add' }))
  const result = await screen.findByRole('dialog', { name: 'Instrument PC added' })
  expect(api.registerAgent).toHaveBeenCalledWith('timsTOF', 'e2')
  expect(result).toHaveTextContent('SPECTARR_AGENT_ID=new-id')
  expect(result).toHaveTextContent('SPECTARR_AGENT_TOKEN=new-token')
  fireEvent.click(within(result).getByRole('button', { name: 'Done' }))
  expect(screen.queryByText(/new-token/)).not.toBeInTheDocument()
})

it('changes the destination', async () => {
  render(<Agents />)
  fireEvent.click((await row()).getByRole('button', { name: 'Destination for Orbitrap PC' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Destination for Orbitrap PC' }))
  fireEvent.change(dialog.getByLabelText('Send new files to'), { target: { value: 'direct' } })
  fireEvent.click(dialog.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(api.updateAgentDestination).toHaveBeenCalledWith('agent-1', 'direct', 'e1'))
})

it('replaces a token only after confirmation', async () => {
  vi.mocked(api.rotateAgentToken).mockResolvedValue({ agent, token: 'second-token' })
  render(<Agents />)
  fireEvent.click((await row()).getByRole('button', { name: 'New token for Orbitrap PC' }))
  expect(api.rotateAgentToken).not.toHaveBeenCalled()
  const confirm = screen.getByRole('dialog', { name: 'New token for Orbitrap PC?' })
  expect(confirm).toHaveTextContent('current token stops working')
  fireEvent.click(within(confirm).getByRole('button', { name: 'Create new token' }))
  expect(await screen.findByText(/SPECTARR_AGENT_ID=agent-1\s+SPECTARR_AGENT_TOKEN=second-token/)).toBeVisible()
})

it('confirms turning off, keeps the dialog open on failure, and turns on directly', async () => {
  vi.mocked(api.updateAgentEnabled).mockRejectedValueOnce(new Error('Server busy')).mockResolvedValue(agent)
  render(<Agents />)
  fireEvent.click((await row()).getByRole('button', { name: 'Turn off Orbitrap PC' }))
  const confirm = within(screen.getByRole('dialog', { name: 'Turn off Orbitrap PC?' }))
  fireEvent.click(confirm.getByRole('button', { name: 'Turn off' }))
  expect(await confirm.findByRole('alert')).toHaveTextContent('Server busy')
  vi.mocked(api.agents).mockResolvedValue([{ ...agent, enabled: false, status: 'disabled' }])
  fireEvent.click(confirm.getByRole('button', { name: 'Turn off' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  fireEvent.click(await screen.findByRole('button', { name: 'Turn on Orbitrap PC' }))
  await waitFor(() => expect(api.updateAgentEnabled).toHaveBeenLastCalledWith('agent-1', true))
})
