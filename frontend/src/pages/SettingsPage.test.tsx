import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { ApiToken, User, WebhookDestination } from '../types'
import { SettingsPage } from './SettingsPage'

const auth = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth.current }))
vi.mock('../api/client', () => ({ api: {
  changePassword: vi.fn(), tokens: vi.fn(), createToken: vi.fn(), deleteToken: vi.fn(), users: vi.fn(), createUser: vi.fn(), updateUser: vi.fn(),
  systemHealth: vi.fn(), webhooks: vi.fn(), createWebhook: vi.fn(), updateWebhook: vi.fn(), deleteWebhook: vi.fn(), webhookDeliveries: vi.fn(), backups: vi.fn()
} }))

const signedIn = (role: string, extra = {}) => ({ user: { role, username: 'pat' }, mode: 'password', allowRemoteNoAuth: false, ...extra })
const token: ApiToken = { id: 't1', name: 'Pipeline', scopes: ['library:read', 'jobs:write'], createdAt: '2026-09-01T00:00:00Z' }
const webhook: WebhookDestination = { id: 'w1', name: 'Searcharr', url: 'https://hooks.example/a', eventFilters: ['artifact.ready'], enabled: true, createdAt: '' }
const users: User[] = [
  { id: 'u1', username: 'pat', displayName: 'Pat', role: 'admin', active: true, createdAt: '' },
  { id: 'u2', username: 'sam', displayName: 'Sam Lee', role: 'viewer', active: true, createdAt: '' }
]
const health = { status: 'ok', version: '1', database: 'ok', storage: 'ok', mcpPublicUrl: undefined as string | undefined }
const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><SettingsPage /></MemoryRouter>)

beforeEach(() => {
  auth.current = signedIn('admin')
  vi.mocked(api.tokens).mockResolvedValue([token])
  vi.mocked(api.users).mockResolvedValue(users)
  vi.mocked(api.systemHealth).mockResolvedValue(health)
  vi.mocked(api.webhooks).mockResolvedValue([webhook])
  vi.mocked(api.webhookDeliveries).mockResolvedValue([])
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

describe('settings tabs', () => {
  const selected = () => within(screen.getByRole('navigation', { name: 'Settings' })).getAllByRole('link').find(link => link.getAttribute('aria-current') === 'page')

  it('opens Account by default and follows tab links', async () => {
    open('/settings')
    expect(selected()).toHaveTextContent('Account')
    fireEvent.click(screen.getByRole('link', { name: 'Users' }))
    expect(await screen.findByText('Sam Lee')).toBeVisible()
    expect(selected()).toHaveTextContent('Users')
  })

  it('accepts old section links', async () => {
    open('/settings?section=users')
    expect(await screen.findByText('Sam Lee')).toBeVisible()
    cleanup()
    open('/settings?section=security')
    expect(selected()).toHaveTextContent('Account')
  })

  it('keeps admin tabs from other roles', () => {
    auth.current = signedIn('viewer')
    open('/settings?tab=users')
    expect(selected()).toHaveTextContent('Account')
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument()
    expect(api.users).not.toHaveBeenCalled()
  })
})

describe('account', () => {
  const fill = (current: string, next: string, repeat: string) => {
    fireEvent.change(screen.getByLabelText('Current password'), { target: { value: current } })
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: next } })
    fireEvent.change(screen.getByLabelText('Repeat new password'), { target: { value: repeat } })
    fireEvent.click(screen.getByRole('button', { name: 'Change password' }))
  }

  it('changes the password only when both entries match', async () => {
    vi.mocked(api.changePassword).mockResolvedValue(undefined)
    open('/settings')
    fill('old', 'a', 'b')
    expect(await screen.findByRole('alert')).toHaveTextContent('do not match')
    expect(api.changePassword).not.toHaveBeenCalled()
    fill('old', 'a', 'a')
    expect(await screen.findByRole('status')).toHaveTextContent('Password changed')
    expect(api.changePassword).toHaveBeenCalledWith('old', 'a')
    expect(screen.getByLabelText('New password')).toHaveValue('')
  })

  it('shows one line when sign-in is turned off', () => {
    auth.current = signedIn('admin', { mode: 'local', localUser: 'pat' })
    open('/settings')
    expect(screen.getByText('Sign-in is turned off.')).toBeVisible()
    expect(screen.queryByLabelText('Current password')).not.toBeInTheDocument()
  })
})

describe('API access', () => {
  it('copies the configured MCP address', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    vi.mocked(api.systemHealth).mockResolvedValue({ ...health, mcpPublicUrl: 'https://spectarr.example/agent/mcp' })
    open('/settings?tab=api')
    expect(await screen.findByText('https://spectarr.example/agent/mcp')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Copy MCP URL' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('https://spectarr.example/agent/mcp'))
    expect(await screen.findByText('Copied')).toBeVisible()
  })

  it('uses port 8281 when no MCP address is configured', async () => {
    open('/settings?tab=api')
    const expected = new URL('/mcp', window.location.origin)
    expected.port = '8281'
    expect(screen.getByText(expected.href)).toBeVisible()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copy MCP URL' })).toBeEnabled())
  })

  it('does not copy an assumed address when the server cannot be reached', async () => {
    vi.mocked(api.systemHealth).mockRejectedValue(new Error('Server unavailable'))
    open('/settings?tab=api')
    expect(await screen.findByText(/Server unavailable/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Copy MCP URL' })).toBeDisabled()
  })

  it('lists permissions in plain words and revokes after confirmation', async () => {
    vi.mocked(api.deleteToken).mockResolvedValue(undefined)
    open('/settings?tab=api')
    expect(await screen.findByText('Read library, Manage jobs')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Revoke Pipeline' }))
    expect(api.deleteToken).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Revoke Pipeline?' })).getByRole('button', { name: 'Revoke token' }))
    await waitFor(() => expect(api.deleteToken).toHaveBeenCalledWith('t1'))
  })

  it('creates a token and shows it once', async () => {
    vi.mocked(api.createToken).mockResolvedValue({ ...token, token: 'sample-secret' })
    open('/settings?tab=api')
    fireEvent.click(screen.getByRole('button', { name: 'Create token' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Create token' }))
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'Script' } })
    fireEvent.click(dialog.getByLabelText('Read library'))
    fireEvent.click(dialog.getByRole('button', { name: 'Create token' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent('Choose what the token can do')
    fireEvent.click(dialog.getByLabelText('Edit library'))
    fireEvent.click(dialog.getByRole('button', { name: 'Create token' }))
    const result = await screen.findByRole('dialog', { name: 'Token created' })
    expect(api.createToken).toHaveBeenCalledWith('Script', ['library:write'])
    expect(result).toHaveTextContent('sample-secret')
    fireEvent.click(within(result).getByRole('button', { name: 'Done' }))
    expect(screen.queryByText('sample-secret')).not.toBeInTheDocument()
  })

  it('switches, deletes and adds webhooks', async () => {
    vi.mocked(api.updateWebhook).mockResolvedValue({ ...webhook, enabled: false })
    vi.mocked(api.deleteWebhook).mockResolvedValue(undefined)
    vi.mocked(api.createWebhook).mockResolvedValue({ ...webhook, signingSecret: 'sample-signing' })
    open('/settings?tab=api')
    fireEvent.click(await screen.findByRole('switch', { name: 'Searcharr' }))
    await waitFor(() => expect(api.updateWebhook).toHaveBeenCalledWith('w1', false))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Delete Searcharr' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Delete Searcharr' }))
    expect(api.deleteWebhook).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Delete Searcharr?' })).getByRole('button', { name: 'Delete webhook' }))
    await waitFor(() => expect(api.deleteWebhook).toHaveBeenCalledWith('w1'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: 'Add webhook' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Add webhook' }))
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'New hook' } })
    fireEvent.change(dialog.getByLabelText('URL'), { target: { value: 'https://hooks.example/b' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Add webhook' }))
    expect(await screen.findByText('sample-signing')).toBeVisible()
    expect(api.createWebhook).toHaveBeenCalledWith({ name: 'New hook', url: 'https://hooks.example/b', eventFilters: ['artifact.ready', 'artifact.metadata_extracted'] })
  })

  it('shows recent deliveries only when there are some', async () => {
    open('/settings?tab=api')
    await screen.findByText('Searcharr')
    expect(screen.queryByText('Recent deliveries')).not.toBeInTheDocument()
    cleanup()
    vi.mocked(api.webhookDeliveries).mockResolvedValue([{ id: 'd1', destinationId: 'w1', status: 'failed', attempts: 5, lastError: 'Connection refused', createdAt: '2026-09-01T00:00:00Z' }])
    open('/settings?tab=api')
    const table = within(await screen.findByRole('table', { name: 'Recent deliveries' }))
    expect(table.getByText('Failed')).toBeVisible()
    expect(table.getByText('Connection refused')).toBeVisible()
  })

  it('does not request webhooks for other roles', async () => {
    auth.current = signedIn('viewer')
    open('/settings?tab=api')
    await screen.findByText('Pipeline')
    expect(screen.queryByText('Webhooks')).not.toBeInTheDocument()
    expect(api.webhooks).not.toHaveBeenCalled()
    expect(api.webhookDeliveries).not.toHaveBeenCalled()
  })
})

describe('users', () => {
  it('changes a role and shows a failure in place', async () => {
    vi.mocked(api.updateUser).mockRejectedValueOnce(new Error('Last admin')).mockResolvedValue(users[1])
    open('/settings?tab=users')
    fireEvent.change(await screen.findByLabelText('Role for sam'), { target: { value: 'operator' } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Last admin')
    expect(api.updateUser).toHaveBeenCalledWith('u2', { role: 'operator' })
  })

  it('disables only after confirmation and enables directly', async () => {
    vi.mocked(api.updateUser).mockResolvedValue(users[1])
    open('/settings?tab=users')
    fireEvent.click(await screen.findByRole('button', { name: 'Disable sam' }))
    expect(api.updateUser).not.toHaveBeenCalled()
    vi.mocked(api.users).mockResolvedValue([users[0], { ...users[1], active: false }])
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Disable Sam Lee?' })).getByRole('button', { name: 'Disable user' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Enable sam' }))
    expect(api.updateUser).toHaveBeenNthCalledWith(1, 'u2', { active: false })
    expect(api.updateUser).toHaveBeenNthCalledWith(2, 'u2', { active: true })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enable sam' })).toBeEnabled())
  })

  it('protects the account that local mode signs in with', async () => {
    auth.current = signedIn('admin', { mode: 'local', localUser: 'pat' })
    open('/settings?tab=users')
    await screen.findByText('Sam Lee')
    expect(screen.queryByLabelText('Role for pat')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Disable pat' })).not.toBeInTheDocument()
  })

  it('adds a user', async () => {
    vi.mocked(api.createUser).mockResolvedValue(users[1])
    open('/settings?tab=users')
    fireEvent.click(await screen.findByRole('button', { name: 'Add user' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Add user' }))
    fireEvent.change(dialog.getByLabelText('Username'), { target: { value: 'kim' } })
    fireEvent.change(dialog.getByLabelText('Display name'), { target: { value: 'Kim' } })
    fireEvent.change(dialog.getByLabelText('Password'), { target: { value: 'x' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Add user' }))
    await waitFor(() => expect(api.createUser).toHaveBeenCalledWith({ username: 'kim', displayName: 'Kim', password: 'x', role: 'viewer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})
