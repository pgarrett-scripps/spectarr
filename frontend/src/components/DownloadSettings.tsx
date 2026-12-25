import { useState } from 'react'
import { remoteApi, type DownloadSettings as DownloadPreference } from '../api/remote'
import { useResource } from '../api/useResource'
import { ApiErrorBanner, LoadingState, Panel } from './Page'

export function DownloadSettings() {
  const resource = useResource(remoteApi.settings, null)
  if (!resource.data) return resource.error ? <ApiErrorBanner message={resource.error} onRetry={resource.refresh} /> : <LoadingState label="Loading download settings" />
  return <DownloadForm initial={resource.data} />
}

function DownloadForm({ initial }: { initial: DownloadPreference }) {
  const [settings, setSettings] = useState(initial)
  const [value, setValue] = useState(String(initial.concurrency))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const locked = busy || settings.restore_mode
  const save = async (concurrency: number | null) => {
    setBusy(true)
    setError(null)
    setSaved(false)
    try {
      const result = await remoteApi.saveSettings(concurrency)
      setSettings(result)
      setValue(String(result.concurrency))
      setSaved(true)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save')
    } finally {
      setBusy(false)
    }
  }
  return <>
    {settings.restore_mode ? <p className="settings-warning">Downloads are locked while this server is in restore mode.</p> : !settings.enabled && <p className="settings-warning">Online downloads are turned off on this server.</p>}
    <Panel>
      <form className="settings-form settings-form-narrow" onSubmit={event => {
        event.preventDefault()
        void save(Number(value))
      }}>
        <label><span>Simultaneous downloads</span><input type="number" required min={1} max={8} step={1} value={value} disabled={locked} onChange={event => {
          setValue(event.target.value)
          setSaved(false)
        }} /></label>
        {error && <div className="modal-error" role="alert">{error}</div>}
        <div className="settings-form-actions">
          <button className="button button-primary" type="submit" disabled={locked || value === String(settings.concurrency)}>Save</button>
          {settings.overridden && <button className="button button-secondary" type="button" disabled={locked} onClick={() => void save(null)}>Reset to default ({settings.default_concurrency})</button>}
          {saved && <span role="status">Saved</span>}
        </div>
      </form>
    </Panel>
  </>
}
