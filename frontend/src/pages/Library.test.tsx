import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { Project } from '../types'
import { Projects } from './Library'

vi.mock('../api/client', async importOriginal => ({ ...await importOriginal<typeof import('../api/client')>(), api: { projects: vi.fn(), createProject: vi.fn(), users: vi.fn(), projectMemberships: vi.fn(), addProjectMembership: vi.fn(), deleteProjectMembership: vi.fn() } }))
const auth = vi.hoisted(() => ({ user: { role: 'admin' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

const projects: Project[] = [
  { id: 'plasma', name: 'Plasma proteomics', description: 'Longitudinal treatment cohort', runCount: 8, sizeBytes: 2048, updatedAt: '2026-09-22T12:00:00Z', metadata: {} },
  { id: 'yeast', name: 'Yeast reference', description: 'Instrument performance', runCount: 3, sizeBytes: 1024, updatedAt: '2026-09-24T12:00:00Z', metadata: {} },
  { id: 'inbox', name: 'Instrument Inbox', systemKey: 'inbox', runCount: 5, sizeBytes: 0, updatedAt: '2026-09-24T12:00:00Z', metadata: {} }
]

beforeEach(() => {
  auth.user.role = 'admin'
  vi.mocked(api.projects).mockResolvedValue(projects)
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})
async function setup() {
  render(<MemoryRouter><Projects /></MemoryRouter>)
  return screen.findByRole('table', { name: 'Projects' })
}

it('finds projects by description and lets a user recover from an empty search', async () => {
  await setup()
  expect(screen.queryByRole('link', { name: 'Instrument Inbox' })).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: 'Search projects' }), { target: { value: ' INSTRUMENT ' } })
  expect(screen.getByRole('link', { name: 'Yeast reference' })).toHaveAttribute('href', '/projects/yeast/runs')
  expect(screen.queryByRole('link', { name: 'Plasma proteomics' })).not.toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: 'Search projects' }), { target: { value: 'missing cohort' } })
  expect(screen.getByRole('heading', { name: 'No matching projects' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Clear search' }))
  expect(screen.getAllByRole('row')).toHaveLength(3)
})

it('sorts by recency, project name, and run count without mutating the cached response', async () => {
  const table = await setup()
  const names = () => within(table).getAllByRole('link').map(link => link.textContent)
  expect(names()).toEqual(['Yeast reference', 'Plasma proteomics'])
  fireEvent.change(screen.getByRole('combobox', { name: 'Sort projects' }), { target: { value: 'name' } })
  expect(names()).toEqual(['Plasma proteomics', 'Yeast reference'])
  fireEvent.change(screen.getByRole('combobox', { name: 'Sort projects' }), { target: { value: 'runs' } })
  expect(names()).toEqual(['Plasma proteomics', 'Yeast reference'])
  expect(projects.map(project => project.id)).toEqual(['plasma', 'yeast', 'inbox'])
})

it('keeps browsing available to viewers without project administration actions', async () => {
  auth.user.role = 'viewer'
  await setup()
  expect(screen.getByRole('link', { name: 'Plasma proteomics' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'New project' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^Members of/ })).not.toBeInTheDocument()
})

it('does not describe a failed project request as an empty library', async () => {
  vi.mocked(api.projects).mockRejectedValueOnce(new Error('Project list unavailable'))
  render(<MemoryRouter><Projects /></MemoryRouter>)
  expect(await screen.findByRole('alert')).toHaveTextContent('Project list unavailable')
  expect(screen.queryByRole('heading', { name: 'No projects yet' })).not.toBeInTheDocument()
})

it('opens a new project after creating it', async () => {
  vi.mocked(api.createProject).mockResolvedValue({ ...projects[0], id: 'liver', name: 'Liver atlas' })
  render(<MemoryRouter initialEntries={['/projects']}><Routes>
    <Route path="/projects" element={<Projects />} />
    <Route path="/projects/:projectId/runs" element={<p>Project page</p>} />
  </Routes></MemoryRouter>)
  fireEvent.click(await screen.findByRole('button', { name: 'New project' }))
  const dialog = screen.getByRole('dialog', { name: 'New project' })
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'Name' }), { target: { value: 'Liver atlas' } })
  fireEvent.submit(within(dialog).getByRole('textbox', { name: 'Name' }).closest('form')!)
  expect(await screen.findByText('Project page')).toBeVisible()
  expect(api.createProject).toHaveBeenCalledWith('Liver atlas', '')
})

it('offers only people who are not members yet and shows a failed removal', async () => {
  const user = { username: 'ana', displayName: 'Ana', role: 'viewer' as const, active: true, createdAt: '' }
  vi.mocked(api.users).mockResolvedValue([{ ...user, id: 'ana' }] as never)
  vi.mocked(api.projectMemberships).mockResolvedValue([{ id: 'm1', projectId: 'plasma', userId: 'ana', role: 'viewer', createdAt: '' }])
  vi.mocked(api.deleteProjectMembership).mockRejectedValue(new Error('Member is locked'))
  await setup()
  fireEvent.click(screen.getByRole('button', { name: 'Members of Plasma proteomics' }))
  const dialog = screen.getByRole('dialog', { name: 'Members of Plasma proteomics' })
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Remove Ana' }))
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Member is locked')
  expect(within(dialog).queryByRole('button', { name: 'Add member' })).not.toBeInTheDocument()
  await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Remove Ana' })).toBeEnabled())
})
