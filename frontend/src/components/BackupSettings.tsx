import { DatabaseBackup } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { formatBytes } from './Data'
import { ApiErrorBanner, LoadingState, Panel } from './Page'
import type { BackupPolicy, BackupStatus } from '../types'

const timestamp = (value: string) => new Date(value).toLocaleString()
const activeLabels: Record<string, string> = {
  queued: 'Backup waiting to start',
  creating: 'Backing up',
  verifying: 'Checking the backup',
  restoring: 'Testing a restore'
}

function statusLabel(data: BackupStatus) {
  if (activeLabels[data.status]) return activeLabels[data.status]
  if (data.status === 'failed' || data.status === 'interrupted') return 'Last backup failed'
  return data.last_success_at ? 'Backed up' : 'No backups yet'
}

export function BackupSettings() {
  const resource = useResource(api.backups, null)
  const refresh = useRef(resource.refresh)
  refresh.current = resource.refresh
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  useEffect(() => {
    const timer = window.setInterval(() => refresh.current(), 5000)
    return () => window.clearInterval(timer)
  }, [])
  const act = async (action: () => Promise<unknown>, report: (message: string | null) => void) => {
    setWorking(true)
    report(null)
    try {
      await action()
      resource.refresh()
    } catch (reason) {
      report(reason instanceof Error ? reason.message : 'That did not work')
    } finally {
      setWorking(false)
    }
  }
  const data = resource.data
  if (!data) return resource.error ? <ApiErrorBanner message={resource.error} onRetry={resource.refresh} /> : <LoadingState label="Loading backups" />
  const busy = working || Boolean(activeLabels[data.status]) || Boolean(resource.error)
  const canRun = data.destination_available && !busy && !data.restore_mode
  const problems = [
    !data.configured ? 'No backup folder. Set SPECTARR_BACKUP_ROOT on the server.' : data.destination_error,
    data.last_error,
    data.last_restore_error !== data.last_error && data.last_restore_error ? `Restore test: ${data.last_restore_error}` : null
  ].filter((problem): problem is string => Boolean(problem))
  return <>
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {data.restore_mode && <p className="settings-warning">Backups are locked while this server is in restore mode.</p>}
    <Panel className="backup-summary">
      <div className="backup-summary-head">
        <h2 aria-live="polite">{statusLabel(data)}</h2>
        {data.configured && <div>
          <button className="button button-secondary" disabled={!canRun || data.history.length === 0} onClick={() => void act(api.checkBackupRestore, setError)}>Test restore</button>
          <button className="button button-primary" disabled={!canRun} onClick={() => void act(api.runBackup, setError)}><DatabaseBackup size={15} /> Back up now</button>
        </div>}
      </div>
      {error && <p className="backup-problem" role="alert">{error}</p>}
      {problems.map(problem => <p className="backup-problem" role="alert" key={problem}>{problem}</p>)}
      {data.same_filesystem && <p className="backup-caution">Backups are on the same disk as the library. A disk failure would lose both.</p>}
      {data.configured && <dl>
        {data.last_success_at && <div><dt>Last backup</dt><dd>{timestamp(data.last_success_at)}</dd></div>}
        {data.next_backup_at && <div><dt>Next backup</dt><dd>{timestamp(data.next_backup_at)}</dd></div>}
        {data.last_restore_at && <div><dt>Last restore test</dt><dd>{timestamp(data.last_restore_at)}</dd></div>}
        {data.destination && <div><dt>Destination</dt><dd><code>{data.destination}</code></dd></div>}
        {data.free_bytes !== null && <div><dt>Free space</dt><dd>{formatBytes(data.free_bytes)}</dd></div>}
      </dl>}
    </Panel>
    {(data.configured || data.policy.enabled) && <PolicyForm key={JSON.stringify(data.policy)} initial={data.policy} busy={busy || data.restore_mode} available={data.destination_available} error={saveError} save={policy => act(() => api.saveBackupPolicy(policy), setSaveError)} />}
    {data.history.length > 0 && <Panel className="table-panel" title="Saved backups">
      <div className="table-scroll" role="region" aria-label="Saved backups" tabIndex={0}><table>
        <caption className="sr-only">Saved backups</caption>
        <thead><tr><th scope="col">Created</th><th scope="col" className="numeric-cell">Files</th><th scope="col" className="numeric-cell">Size</th><th scope="col">Folder</th></tr></thead>
        <tbody>{data.history.map(snapshot => <tr key={snapshot.id}><td>{timestamp(snapshot.created_at)}</td><td className="numeric-cell">{snapshot.artifact_objects.toLocaleString()}</td><td className="numeric-cell">{formatBytes(snapshot.byte_size)}</td><td><code title={`${data.destination}/spectarr-${data.instance_id}/${snapshot.id}`}>{snapshot.id}</code></td></tr>)}</tbody>
      </table></div>
    </Panel>}
  </>
}

function PolicyForm({ initial, busy, available, error, save }: { initial: BackupPolicy, busy: boolean, available: boolean, error: string | null, save: (policy: BackupPolicy) => Promise<void> }) {
  const [policy, setPolicy] = useState(initial)
  const changed = JSON.stringify(policy) !== JSON.stringify(initial)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    void save(policy)
  }
  return <Panel title="Schedule">
    <form className="settings-form" onSubmit={submit}>
      <label className="check-field"><input type="checkbox" checked={policy.enabled} disabled={busy || (!available && !policy.enabled)} onChange={event => setPolicy({ ...policy, enabled: event.target.checked })} /><span>Back up automatically</span></label>
      <div className="settings-form-row">
        <label><span>Every (days)</span><input type="number" required min={1} max={365} value={policy.every_days} disabled={busy} onChange={event => setPolicy({ ...policy, every_days: Number(event.target.value) })} /></label>
        <label><span>Time (UTC)</span><input type="time" required value={policy.time_utc} disabled={busy} onChange={event => setPolicy({ ...policy, time_utc: event.target.value })} /></label>
        <label><span>Backups to keep</span><input type="number" required min={1} max={1000} value={policy.keep_last} disabled={busy} onChange={event => setPolicy({ ...policy, keep_last: Number(event.target.value) })} /></label>
        <label><span>Test restore every (days)</span><input type="number" required min={1} max={365} value={policy.restore_every_days} disabled={busy} onChange={event => setPolicy({ ...policy, restore_every_days: Number(event.target.value) })} /></label>
      </div>
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="settings-form-actions"><button type="submit" className="button button-primary" disabled={busy || !changed || (policy.enabled && !available)}>Save schedule</button></div>
    </form>
  </Panel>
}
