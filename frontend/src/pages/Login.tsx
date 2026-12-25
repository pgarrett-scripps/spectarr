import { FlaskConical } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { LoadingState } from '../components/Page'

export function Login() {
  const auth = useAuth()
  const [error, setError] = useState<string | null>(null)
  const [configurationError, setConfigurationError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [firstRun, setFirstRun] = useState(false)
  const [checking, setChecking] = useState(true)

  useEffect(() => {
    api.bootstrapStatus()
      .then(setFirstRun)
      .catch(reason => setConfigurationError(reason instanceof Error ? reason.message : 'Could not reach Spectarr'))
      .finally(() => setChecking(false))
  }, [])

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    const username = String(form.get('username'))
    const password = String(form.get('password'))
    setError(null)
    setSubmitting(true)
    try {
      if (firstRun) await auth.bootstrap(username, password)
      else await auth.login(username, password)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : firstRun ? 'Could not create the account' : 'Could not sign in')
    } finally {
      setSubmitting(false)
    }
  }

  return <main className="login-page">
    <section className="login-card">
      <div className="login-brand"><span><FlaskConical size={25} /></span><strong>Spectarr</strong></div>
      {checking && <LoadingState label="Connecting" />}
      {configurationError && <div className="modal-error login-error" role="alert">{configurationError}</div>}
      {!checking && !configurationError && <>
        <h1 className={firstRun ? undefined : 'sr-only'}>{firstRun ? 'Create admin account' : 'Sign in'}</h1>
        <form onSubmit={event => void submit(event)}>
          <label><span>Username</span><input name="username" required autoComplete="username" autoFocus /></label>
          <label><span>Password</span><input name="password" type="password" required autoComplete={firstRun ? 'new-password' : 'current-password'} /></label>
          {error && <div className="modal-error login-error" role="alert">{error}</div>}
          <button className="button button-primary" type="submit" disabled={submitting}>{firstRun ? 'Create account' : 'Sign in'}</button>
        </form>
      </>}
    </section>
  </main>
}
