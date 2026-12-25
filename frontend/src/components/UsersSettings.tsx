import { Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import type { User, UserRole } from '../types'
import { formatRelativeDate } from './Data'
import { ConfirmDialog, Dialog } from './Dialog'
import { ApiErrorBanner, LoadingState, Panel } from './Page'

const roles: Array<{ value: UserRole, label: string }> = [
  { value: 'admin', label: 'Admin' },
  { value: 'operator', label: 'Operator' },
  { value: 'viewer', label: 'Viewer' },
  { value: 'service', label: 'Service' }
]

export function UsersSettings() {
  const auth = useAuth()
  const resource = useResource<User[]>(api.users, [])
  const [creating, setCreating] = useState(false)
  const [disabling, setDisabling] = useState<User | null>(null)
  const [updating, setUpdating] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const update = async (user: User, values: { role?: UserRole, active?: boolean }) => {
    setUpdating(true)
    setError(null)
    try {
      await api.updateUser(user.id, values)
      resource.refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not update the user')
    } finally {
      setUpdating(false)
    }
  }

  return <>
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    <Panel className="table-panel" title="Users" actions={<button className="button button-primary button-small" onClick={() => setCreating(true)}><Plus size={14} /> Add user</button>}>
      {error && <div className="modal-error" role="alert">{error}</div>}
      {resource.loading && resource.data.length === 0 ? <LoadingState label="Loading users" /> : <div className="table-scroll" role="region" aria-label="Users" tabIndex={0}><table className="users-table stacked-table">
        <caption className="sr-only">Users</caption>
        <thead><tr><th scope="col">Name</th><th scope="col">Role</th><th scope="col">Status</th><th scope="col">Last sign-in</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{resource.data.map(user => {
          const required = auth.mode === 'local' && user.username === auth.localUser
          return <tr key={user.id}>
            <td><strong>{user.displayName}</strong>{user.displayName !== user.username && <small>{user.username}</small>}</td>
            <td>{required ? 'Admin' : <select aria-label={`Role for ${user.username}`} value={user.role} disabled={updating} onChange={event => void update(user, { role: event.target.value as UserRole })}>{roles.map(role => <option key={role.value} value={role.value}>{role.label}</option>)}</select>}</td>
            <td><span className={`status-badge ${user.active ? 'status-ready' : 'status-off'}`}>{user.active ? 'Active' : 'Disabled'}</span></td>
            <td className="muted-cell" data-label="Last sign-in">{user.lastLoginAt && <time dateTime={user.lastLoginAt} title={new Date(user.lastLoginAt).toLocaleString()}>{formatRelativeDate(user.lastLoginAt)}</time>}</td>
            <td className="row-action">{!required && <button className="button button-ghost button-small" aria-label={`${user.active ? 'Disable' : 'Enable'} ${user.username}`} disabled={updating} onClick={() => user.active ? setDisabling(user) : void update(user, { active: true })}>{user.active ? 'Disable' : 'Enable'}</button>}</td>
          </tr>
        })}</tbody>
      </table></div>}
    </Panel>
    {creating && <AddUserDialog onClose={() => setCreating(false)} onCreated={resource.refresh} />}
    {disabling && <ConfirmDialog title={`Disable ${disabling.displayName}?`} message="They will not be able to sign in." action="Disable user" onConfirm={() => api.updateUser(disabling.id, { active: false }).then(resource.refresh)} onClose={() => setDisabling(null)} />}
  </>
}

function AddUserDialog({ onClose, onCreated }: { onClose: () => void, onCreated: () => void }) {
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    setSubmitting(true)
    setError(null)
    try {
      await api.createUser({
        username: String(form.get('username')),
        displayName: String(form.get('displayName')),
        password: String(form.get('password')),
        role: String(form.get('role')) as UserRole
      })
      onCreated()
      onClose()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not add the user')
      setSubmitting(false)
    }
  }
  return <Dialog title="Add user" busy={submitting} onClose={onClose}>
    <form onSubmit={event => void create(event)}><fieldset className="modal-fields form-fields" disabled={submitting}>
      <label><span>Username</span><input name="username" required autoFocus autoComplete="off" /></label>
      <label><span>Display name</span><input name="displayName" required autoComplete="off" /></label>
      <label><span>Password</span><input name="password" type="password" required autoComplete="new-password" /></label>
      <label><span>Role</span><select name="role" defaultValue="viewer">{roles.map(role => <option key={role.value} value={role.value}>{role.label}</option>)}</select></label>
    </fieldset>
    {error && <div className="modal-error" role="alert">{error}</div>}
    <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting}>Add user</button></div></form>
  </Dialog>
}
