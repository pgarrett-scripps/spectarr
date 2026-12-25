import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { Login } from './Login'

const auth = vi.hoisted(() => ({ login: vi.fn(), bootstrap: vi.fn() }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }))
vi.mock('../api/client', () => ({ api: { bootstrapStatus: vi.fn() } }))
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

async function submit(button: string) {
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'pat' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'x' } })
  fireEvent.click(screen.getByRole('button', { name: button }))
}

it('signs in and shows a rejected sign-in', async () => {
  vi.mocked(api.bootstrapStatus).mockResolvedValue(false)
  auth.login.mockRejectedValue(new Error('Wrong username or password'))
  render(<Login />)
  await submit('Sign in')
  expect(await screen.findByRole('alert')).toHaveTextContent('Wrong username or password')
  expect(auth.login).toHaveBeenCalledWith('pat', 'x')
  expect(screen.queryByText('Create admin account')).not.toBeInTheDocument()
})

it('creates the admin account on first run', async () => {
  vi.mocked(api.bootstrapStatus).mockResolvedValue(true)
  auth.bootstrap.mockResolvedValue(undefined)
  render(<Login />)
  expect(await screen.findByRole('heading', { name: 'Create admin account' })).toBeVisible()
  await submit('Create account')
  await waitFor(() => expect(auth.bootstrap).toHaveBeenCalledWith('pat', 'x'))
  expect(auth.login).not.toHaveBeenCalled()
})

it('hides the form when the server cannot be reached', async () => {
  vi.mocked(api.bootstrapStatus).mockRejectedValue(new Error('No connection'))
  render(<Login />)
  expect(await screen.findByRole('alert')).toHaveTextContent('No connection')
  expect(screen.queryByLabelText('Username')).not.toBeInTheDocument()
})
