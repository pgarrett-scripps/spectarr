import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { Panel } from './Page'

export function AccountSettings() {
  const auth = useAuth()
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (auth.mode === 'local') return auth.allowRemoteNoAuth
    ? <p className="settings-warning">Sign-in is turned off, including for other computers.</p>
    : <p className="settings-line">Sign-in is turned off.</p>

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (saving) return
    const target = event.currentTarget
    const form = new FormData(target)
    const newPassword = String(form.get('newPassword'))
    setError(null)
    setSaved(false)
    if (newPassword !== String(form.get('confirmation'))) {
      setError('The new passwords do not match')
      return
    }
    setSaving(true)
    try {
      await api.changePassword(String(form.get('currentPassword')), newPassword)
      target.reset()
      setSaved(true)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not change the password')
    } finally {
      setSaving(false)
    }
  }

  return <Panel title="Change password">
    <form className="settings-form settings-form-narrow" onSubmit={event => void save(event)}>
      <label><span>Current password</span><input name="currentPassword" type="password" required autoComplete="current-password" /></label>
      <label><span>New password</span><input name="newPassword" type="password" required autoComplete="new-password" /></label>
      <label><span>Repeat new password</span><input name="confirmation" type="password" required autoComplete="new-password" /></label>
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="settings-form-actions"><button className="button button-primary" type="submit" disabled={saving}>Change password</button>{saved && <span role="status">Password changed. Other devices were signed out.</span>}</div>
    </form>
  </Panel>
}
