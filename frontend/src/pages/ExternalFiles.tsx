import { ChevronLeft, ChevronRight, Plus, Search } from 'lucide-react'
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../api/client'
import { externalApi, type ExternalEntry, type ExternalLocation, type ExternalPage, type ExternalRoot, type ExternalTask } from '../api/external'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { formatBytes } from '../components/Data'
import { ConfirmDialog, Dialog } from '../components/Dialog'
import { ApiErrorBanner, EmptyState, LoadingState } from '../components/Page'
import { ProjectHeader } from '../components/ProjectHeader'
import type { Experiment, InstrumentAgent, Project } from '../types'

const taskLabels: Record<string, string> = { scan: 'Scan', verify: 'Check', import: 'Import' }
const taskLabel = (task: ExternalTask) => taskLabels[task.kind] ?? 'Request'
const pendingTask = (tasks: ExternalTask[] = []) => tasks.find(task => task.state === 'pending')
const reason = (cause: unknown) => cause instanceof Error ? cause.message : 'Something went wrong'
const time = (value: string) => new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })

function locationProblem(location: ExternalLocation) {
  if (!location.enabled) return 'Folder paused'
  if (location.root_status === 'unavailable') return 'Folder not reachable'
  if (location.agent_freshness === 'stale') return 'Computer offline'
  if (location.root_freshness === 'stale' || location.freshness === 'stale') return 'Not checked recently'
  if (location.root_status === 'partial') return 'Last scan incomplete'
  if (location.status === 'not_found') return 'Missing from folder'
  return location.status === 'observed' ? '' : 'Needs a new scan'
}

function folderStatus(root: ExternalRoot) {
  if (!root.enabled) return 'Paused'
  if (root.status === 'unavailable') return 'Not reachable'
  if (root.status === 'scanning') return 'Scanning'
  if (root.status === 'partial') return 'Last scan incomplete'
  if (root.status !== 'available') return 'Needs a scan'
  return root.freshness === 'stale' ? 'Not checked recently' : 'Available'
}

export function ExternalFiles() {
  const { projectId = '' } = useParams()
  return <ExternalInventory key={projectId} projectId={projectId} />
}

export function ExternalInventory({ projectId }: { projectId: string }) {
  const auth = useAuth()
  const admin = auth.user?.role === 'admin'
  const canEdit = admin || auth.user?.role === 'operator'
  const project = useResource<Project | null>(() => api.project(projectId), null, projectId)
  const [roots, setRoots] = useState<ExternalRoot[]>([])
  const [page, setPage] = useState<ExternalPage>({ items: [], total: 0, next_cursor: null })
  const [tasks, setTasks] = useState<Record<string, ExternalTask[]>>({})
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [cursors, setCursors] = useState([''])
  const [selected, setSelected] = useState<ExternalEntry | null>(null)
  const [adding, setAdding] = useState(false)
  const [accepting, setAccepting] = useState<ExternalRoot | null>(null)
  const [error, setError] = useState('')
  const [folderError, setFolderError] = useState({ id: '', text: '' })
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const running = useRef(false)
  const generation = useRef(0)
  const fetching = useRef(false)
  const cursor = cursors[cursors.length - 1]

  const load = useCallback(async () => {
    const current = ++generation.current
    fetching.current = true
    try {
      const [folders, files, choices] = await Promise.all([externalApi.roots(projectId), externalApi.search(projectId, search, cursor), api.experiments(projectId)])
      const recent = await Promise.all(folders.items.map(async root => [root.id, (await externalApi.tasks(root.id)).items] as const))
      if (current !== generation.current) return
      setRoots(folders.items)
      setPage(files)
      setExperiments(choices)
      setTasks(Object.fromEntries(recent))
      setError('')
    } catch (cause) {
      if (current === generation.current) setError(reason(cause))
    } finally {
      if (current === generation.current) {
        fetching.current = false
        setLoading(false)
      }
    }
  }, [projectId, search, cursor])

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => { if (!fetching.current) void load() }, 5000)
    return () => {
      generation.current += 1
      window.clearInterval(timer)
    }
  }, [load])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (query.trim() === search) return
      setCursors([''])
      setSearch(query.trim())
    }, 250)
    return () => window.clearTimeout(timer)
  }, [query, search])

  const action = async (work: () => Promise<unknown>) => {
    if (running.current) return
    running.current = true
    setBusy(true)
    try {
      await work()
      await load()
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  const folderAction = async (id: string, work: () => Promise<unknown>) => {
    setFolderError({ id: '', text: '' })
    try {
      await action(work)
    } catch (cause) {
      setFolderError({ id, text: reason(cause) })
    }
  }
  const entry = selected && (page.items.find(item => item.id === selected.id) ?? selected)

  return <>
    <ProjectHeader projectId={projectId} name={project.data?.name ?? ''} active="external" actions={admin && <button className="button button-primary" onClick={() => setAdding(true)}><Plus size={16} /> Add folder</button>} />
    {error && <ApiErrorBanner message={error} onRetry={() => void load()} />}
    {loading ? <LoadingState label="Loading files" /> : roots.length === 0 && !error ? <section className="panel"><EmptyState title="No external folders" /></section> : <>
      {roots.length > 0 && <section className="panel table-panel external-folders"><div className="table-scroll" role="region" aria-label="Folders" tabIndex={0}><table>
        <thead><tr><th scope="col">Folder</th><th scope="col">Status</th>{canEdit && <th scope="col"><span className="sr-only">Actions</span></th>}</tr></thead>
        <tbody>{roots.map(root => {
          const pending = pendingTask(tasks[root.id])
          const latest = tasks[root.id]?.[0]
          const problem = root.error || (latest?.state === 'failed' ? latest.error : '')
          return <tr key={root.id}>
            <td className="external-name"><strong>{root.label}</strong><small>{root.path}</small></td>
            <td className="external-status">
              <span>{pending ? `${taskLabel(pending)} waiting` : folderStatus(root)}</span>
              {problem && <small className="external-problem">{problem}</small>}
              {folderError.id === root.id && <small className="external-problem" role="alert">{folderError.text}</small>}
            </td>
            {canEdit && <td><div className="row-actions">
              {pending
                ? <button className="button button-secondary button-small" onClick={() => void folderAction(root.id, () => externalApi.cancel(pending.id))} aria-label={`Cancel ${taskLabel(pending).toLowerCase()} of ${root.label}`} disabled={busy}>Cancel {taskLabel(pending).toLowerCase()}</button>
                : <button className="button button-secondary button-small" onClick={() => void folderAction(root.id, () => externalApi.queue(root.id, 'scan'))} aria-label={`Scan ${root.label}`} disabled={busy || !root.enabled}>Scan</button>}
              {admin && (root.error || root.status === 'unavailable') && <button className="button button-ghost button-small" onClick={() => setAccepting(root)} aria-label={`Revalidate ${root.label}`} disabled={busy}>Revalidate</button>}
              {admin && <button className="button button-ghost button-small" onClick={() => void folderAction(root.id, () => externalApi.update(root.id, !root.enabled))} aria-label={`${root.enabled ? 'Pause' : 'Resume'} ${root.label}`} disabled={busy}>{root.enabled ? 'Pause' : 'Resume'}</button>}
            </div></td>}
          </tr>
        })}</tbody>
      </table></div></section>}

      {(page.total > 0 || search || query) && <>
        <div className="list-toolbar">
          <label className="table-search external-search"><Search size={16} aria-hidden="true" /><span className="sr-only">Search files</span><input name="search" type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search files" /></label>
          <span className="muted-cell list-toolbar-end" role="status">{page.total.toLocaleString()} {page.total === 1 ? 'file' : 'files'}</span>
        </div>
        <section className="panel table-panel">
          {page.items.length === 0 ? <EmptyState title="No matching files" /> : <div className="table-scroll" role="region" aria-label="External files" tabIndex={0}><table className="external-files">
            <thead><tr><th scope="col">File</th><th scope="col">Folder</th><th scope="col" className="wide-only">Format</th><th scope="col" className="numeric-cell">Size</th><th scope="col" className="wide-only">Last seen</th></tr></thead>
            <tbody>{page.items.map(item => {
              const location = item.locations.find(value => value.status === 'observed') ?? item.locations[0]
              const problem = location && locationProblem(location)
              return <tr key={item.id}>
                <td className="external-name"><button className="row-link external-open" onClick={() => setSelected(item)}>{item.name}</button></td>
                <td>{location?.root_label}{problem && <small className="external-problem">{problem}</small>}</td>
                <td className="wide-only">{item.format}</td>
                <td className="numeric-cell">{location && formatBytes(location.byte_size)}</td>
                <td className="wide-only">{location && time(location.observed_at)}</td>
              </tr>
            })}</tbody>
          </table></div>}
          {(cursors.length > 1 || page.next_cursor) && <nav className="pager" aria-label="Pages">
            <span>Page {cursors.length}</span>
            <button className="icon-button" onClick={() => setCursors(current => current.slice(0, -1))} aria-label="Previous page" disabled={cursors.length === 1}><ChevronLeft size={18} /></button>
            <button className="icon-button" onClick={() => setCursors(current => page.next_cursor ? [...current, page.next_cursor] : current)} aria-label="Next page" disabled={!page.next_cursor}><ChevronRight size={18} /></button>
          </nav>}
        </section>
      </>}
    </>}
    {entry && <ExternalDetail key={entry.id} entry={entry} tasks={tasks} experiments={experiments} canEdit={canEdit} busy={busy} action={action} onClose={() => setSelected(null)} />}
    {adding && <AddFolder projectId={projectId} onAdded={load} onClose={() => setAdding(false)} />}
    {accepting && <ConfirmDialog title={`Revalidate ${accepting.label}?`} message="Use this after the disk was replaced or remounted. The folder needs a new scan afterwards." action="Revalidate folder" onConfirm={() => action(() => externalApi.update(accepting.id, accepting.enabled, true))} onClose={() => setAccepting(null)} />}
  </>
}

function AddFolder({ projectId, onAdded, onClose }: { projectId: string, onAdded: () => Promise<void>, onClose: () => void }) {
  const agents = useResource<InstrumentAgent[]>(() => api.agents(), [])
  const [form, setForm] = useState({ label: '', path: '', agent_id: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await externalApi.register({ ...form, project_id: projectId })
      await onAdded()
      onClose()
    } catch (cause) {
      setError(reason(cause))
      setBusy(false)
    }
  }
  return <Dialog title="Add folder" onClose={onClose} busy={busy}>
    {!agents.loading && !agents.error && agents.data.length === 0
      ? <div className="modal-fields"><p>No computers are connected. <Link to="/instruments">Connect one under Instruments</Link> first.</p></div>
      : <form className="modal-fields" onSubmit={event => void submit(event)}>
          <label><span>Name</span><input name="label" required value={form.label} onChange={event => setForm({ ...form, label: event.target.value })} /></label>
          <label><span>Computer</span><select name="agent" required value={form.agent_id} onChange={event => setForm({ ...form, agent_id: event.target.value })}><option value="">Choose a computer</option>{agents.data.map(agent => <option key={agent.id} value={agent.id}>{agent.name}</option>)}</select></label>
          <label><span>Path on that computer</span><input name="path" required placeholder="/mnt/research/archive" value={form.path} onChange={event => setForm({ ...form, path: event.target.value })} /><small>Must also be allowed in the agent settings on that computer.</small></label>
        {(error || agents.error) && <p className="modal-error" role="alert">{error || agents.error}</p>}
        <div className="modal-actions"><button type="button" className="button button-secondary" onClick={onClose} disabled={busy}>Cancel</button><button type="submit" className="button button-primary" disabled={busy}>{busy ? 'Adding' : 'Add folder'}</button></div>
      </form>}
  </Dialog>
}

const factLabels: Record<string, string> = { not_found: 'Missing from folder', observed: 'Seen', failed: 'Check failed', unavailable: 'Folder not reachable' }
function historyLabel(facts: Record<string, unknown>) {
  if (facts.artifact_id) return 'Imported'
  if (facts.error) return `Check failed: ${facts.error}`
  if (facts.sha256) return 'Contents checked'
  if (typeof facts.status === 'string' && factLabels[facts.status]) return factLabels[facts.status]
  return typeof facts.byte_size === 'number' ? `Seen, ${formatBytes(facts.byte_size)}` : 'Seen'
}

function ExternalDetail({ entry, tasks, experiments, canEdit, busy, action, onClose }: {
  entry: ExternalEntry, tasks: Record<string, ExternalTask[]>, experiments: Experiment[], canEdit: boolean, busy: boolean
  action: (work: () => Promise<unknown>) => Promise<void>, onClose: () => void
}) {
  const [experimentId, setExperimentId] = useState('')
  const [matches, setMatches] = useState<ExternalEntry[] | null>(null)
  const [history, setHistory] = useState<{ id: string, text: string, at: string }[] | null>(null)
  const [error, setError] = useState('')
  const run = async (work: () => Promise<unknown>) => {
    setError('')
    try {
      await action(work)
    } catch (cause) {
      setError(reason(cause))
    }
  }
  return <Dialog title={entry.name} onClose={onClose} busy={false}>
    <div className="external-detail">
      {entry.locations.map(location => {
        const pending = pendingTask(tasks[location.root_id])
        const problem = locationProblem(location)
        const candidates = matches?.flatMap(match => match.locations.filter(value => value.status === 'observed' && value.revision_id).map(value => ({ match, value })))
        return <section key={location.id}>
          {problem && <p className="external-problem">{problem}</p>}
          <dl className="fact-list">
            <div><dt>Computer</dt><dd>{location.host}</dd></div>
            <div><dt>Path</dt><dd>{location.root_path}/{location.relative_path}</dd></div>
            <div><dt>Size</dt><dd>{formatBytes(location.byte_size)}</dd></div>
            {location.verified_at && <div><dt>Contents checked</dt><dd>{time(location.verified_at)}</dd></div>}
            {location.sha256 && <div><dt>SHA-256</dt><dd><code>{location.sha256}</code></dd></div>}
          </dl>
          {pending && <p role="status">{taskLabel(pending)} waiting for {location.host}</p>}
          {canEdit && location.enabled && location.status === 'observed' && <div className="external-actions">
            {location.revision_id ? <>
              <label><span>Import into experiment</span><select name="experiment" value={experimentId} onChange={event => setExperimentId(event.target.value)}><option value="">Choose an experiment</option>{experiments.map(experiment => <option key={experiment.id} value={experiment.id}>{experiment.name}</option>)}</select></label>
              <button className="button button-secondary" onClick={() => void run(() => externalApi.queue(location.root_id, 'verify', { location_id: location.id }))} disabled={busy || Boolean(pending)}>Check again</button>
              <button className="button button-primary" onClick={() => void run(() => externalApi.queue(location.root_id, 'import', { location_id: location.id, revision_id: location.revision_id, experiment_id: experimentId }))} disabled={busy || !experimentId || Boolean(pending)}>Import</button>
            </> : <>
              <span>Check the contents before importing.</span>
              <button className="button button-primary" onClick={() => void run(() => externalApi.queue(location.root_id, 'verify', { location_id: location.id }))} disabled={busy || Boolean(pending)}>Check contents</button>
            </>}
          </div>}
          {canEdit && location.status === 'not_found' && location.revision_id && <div className="external-moved">
            {candidates?.length ? candidates.map(({ match, value }) => <div key={value.id}><span>{match.name}<small>{value.root_label}/{value.relative_path}</small></span><button className="button button-secondary button-small" onClick={() => void run(async () => {
              await externalApi.relocate(location, value)
              setMatches(null)
            })} aria-label={`It moved to ${value.root_label}/${value.relative_path}`} disabled={busy}>It moved here</button></div>)
              : <button className="button button-secondary" onClick={() => void run(async () => setMatches((await externalApi.matches(entry.id)).items))} disabled={busy}>Find where it moved</button>}
            {candidates?.length === 0 && <p role="status">No identical file found</p>}
          </div>}
        </section>
      })}
      {error && <p className="modal-error" role="alert">{error}</p>}
      <details onToggle={event => {
        if (event.currentTarget.open) void externalApi.history(entry.id)
          .then(value => setHistory(value.items.map(item => ({ id: item.id, at: item.created_at, text: historyLabel(item.facts) }))))
          .catch(cause => setError(reason(cause)))
      }}><summary>History</summary>
        {history?.length === 0 && <p>Nothing recorded yet</p>}
        {history && history.length > 0 && <ul className="external-history">{history.map(item => <li key={item.id}><span>{item.text}</span><time dateTime={item.at}>{time(item.at)}</time></li>)}</ul>}
      </details>
    </div>
  </Dialog>
}
