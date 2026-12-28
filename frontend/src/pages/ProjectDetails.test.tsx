import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { ProjectDetails } from './ProjectDetails'

vi.mock('../api/client', () => ({ api: { project: vi.fn(), updateProject: vi.fn() } }))
const auth = vi.hoisted(() => ({ user: { id: 'user-1', role: 'operator' } }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))

const project = { id: 'p1', name: 'Study', description: 'Old', runCount: 1, sizeBytes: 0, updatedAt: '' }
const open = () => render(<RouterProvider router={createMemoryRouter([{ path: '/projects/:projectId/details', element: <ProjectDetails /> }], { initialEntries: ['/projects/p1/details'] })} />)

afterEach(() => {
  cleanup()
  auth.user.role = 'operator'
  vi.clearAllMocks()
})

it('saves the name and description and keeps a failed edit', async () => {
  vi.mocked(api.project).mockResolvedValue(project)
  vi.mocked(api.updateProject).mockRejectedValueOnce(new Error('Name is taken')).mockResolvedValue(project)
  open()
  const name = await screen.findByLabelText('Project name')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  fireEvent.change(name, { target: { value: ' Renamed ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Name is taken')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved')).toBeVisible()
  expect(api.updateProject).toHaveBeenLastCalledWith('p1', { name: 'Renamed', description: 'Old' })
  await waitFor(() => expect(screen.getByLabelText('Project name')).toHaveValue('Renamed'))
})

it('is read only for viewers', async () => {
  auth.user.role = 'viewer'
  vi.mocked(api.project).mockResolvedValue(project)
  open()
  expect(await screen.findByLabelText('Project name')).toHaveAttribute('readonly')
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})
