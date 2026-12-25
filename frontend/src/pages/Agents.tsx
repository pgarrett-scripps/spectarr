import { Plus } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { CopyField } from '../components/CopyField'
import { formatRelativeDate } from '../components/Data'
import { ConfirmDialog, Dialog } from '../components/Dialog'
import { ApiErrorBanner, EmptyState, LoadingState, PageHeader } from '../components/Page'
import type { Experiment, InstrumentAgent, Project } from '../types'
import { destinationLabel, resolveDestination } from './agentDestination'

const statuses: Record<InstrumentAgent['status'], { label: string, className: string }> = {
  online: { label: 'Online', className: 'status-ready' },
  offline: { label: 'Offline', className: 'status-failed' },
  degraded: { label: 'Has a problem', className: 'status-warning' },
  disabled: { label: 'Off', className: 'status-off' }
}

type Credentials = { title: string, id: string, token: string }

export function Agents() {
  const agents = useResource<InstrumentAgent[]>(api.agents, [])
  const projects = useResource<Project[]>(api.projects, [])
  const experiments = useResource<Experiment[]>(() => api.experiments(), [])
  const [adding, setAdding] = useState(false)
  const [moving, setMoving] = useState<InstrumentAgent | null>(null)
  const [renewing, setRenewing] = useState<InstrumentAgent | null>(null)
  const [stopping, setStopping] = useState<InstrumentAgent | null>(null)
  const [credentials, setCredentials] = useState<Credentials | null>(null)
  const [updating, setUpdating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const refresh = useRef(agents.refresh)
  refresh.current = agents.refresh
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) refresh.current() }, 15_000)
    return () => window.clearInterval(timer)
  }, [])

  const turnOn = async (agent: InstrumentAgent) => {
    setUpdating(true)
    setError(null)
    try {
      await api.updateAgentEnabled(agent.id, true)
      agents.refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `Could not turn on ${agent.name}`)
    } finally {
      setUpdating(false)
    }
  }

  const loaded = !agents.loading && !agents.error
  const empty = loaded && agents.data.length === 0
  return <>
    <PageHeader title="Instruments" actions={empty ? undefined : <button className="button button-primary" onClick={() => setAdding(true)}><Plus size={16} /> Add instrument PC</button>} />
    {agents.error && <ApiErrorBanner message={agents.error} onRetry={agents.refresh} />}
    {projects.error && <ApiErrorBanner message={`Projects: ${projects.error}`} onRetry={projects.refresh} />}
    {experiments.error && <ApiErrorBanner message={`Experiments: ${experiments.error}`} onRetry={experiments.refresh} />}
    {error && <div className="message-banner" role="alert">{error}</div>}
    {agents.loading && agents.data.length === 0 && <LoadingState label="Loading instruments" />}
    {empty && <EmptyState title="No instrument PCs" action="Add instrument PC" onAction={() => setAdding(true)} />}
    {agents.data.length > 0 && <section className="panel table-panel"><div className="table-scroll" role="region" aria-label="Instrument PCs" tabIndex={0}><table className="agents-table stacked-table">
      <caption className="sr-only">Instrument PCs</caption>
      <thead><tr><th scope="col">Name</th><th scope="col">Status</th><th scope="col">Destination</th><th scope="col">Last seen</th><th scope="col" className="numeric-cell">Waiting files</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{agents.data.map(agent => {
        const status = statuses[agent.status] ?? statuses.offline
        const destination = destinationLabel(agent, experiments.data, projects.data)
        return <tr key={agent.id}>
          <td><strong>{agent.name}</strong>{agent.lastError && <p className="row-error">{agent.lastError}</p>}</td>
          <td><span className={`status-badge ${status.className}`}>{status.label}</span></td>
          <td data-label="Destination">{destination ?? (!experiments.loading && !experiments.error && <span className="status-badge status-warning">Not set</span>)}</td>
          <td className="muted-cell" data-label="Last seen">{agent.lastSeenAt ? <time dateTime={agent.lastSeenAt} title={new Date(agent.lastSeenAt).toLocaleString()}>{formatRelativeDate(agent.lastSeenAt)}</time> : 'Never'}</td>
          <td className="numeric-cell" data-label="Waiting files">{agent.backlog.toLocaleString()}</td>
          <td className="row-action"><div className="row-buttons">
            <button className="button button-ghost button-small" aria-label={`Destination for ${agent.name}`} onClick={() => setMoving(agent)}>Destination</button>
            <button className="button button-ghost button-small" aria-label={`New token for ${agent.name}`} onClick={() => setRenewing(agent)}>New token</button>
            <button className="button button-ghost button-small" aria-label={`Turn ${agent.enabled ? 'off' : 'on'} ${agent.name}`} disabled={updating} onClick={() => agent.enabled ? setStopping(agent) : void turnOn(agent)}>{agent.enabled ? 'Turn off' : 'Turn on'}</button>
          </div></td>
        </tr>
      })}</tbody>
    </table></div></section>}
    {adding && <AgentDialog projects={projects.data} experiments={experiments.data} onClose={() => setAdding(false)} onSaved={created => {
      setAdding(false)
      if (created) setCredentials({ ...created, title: 'Instrument PC added' })
      agents.refresh()
    }} />}
    {moving && <AgentDialog agent={moving} projects={projects.data} experiments={experiments.data} onClose={() => setMoving(null)} onSaved={() => {
      setMoving(null)
      agents.refresh()
    }} />}
    {renewing && <ConfirmDialog title={`New token for ${renewing.name}?`} message="The current token stops working immediately." action="Create new token" onConfirm={async () => {
      const result = await api.rotateAgentToken(renewing.id)
      setCredentials({ title: `New token for ${renewing.name}`, id: renewing.id, token: result.token })
      agents.refresh()
    }} onClose={() => setRenewing(null)} />}
    {stopping && <ConfirmDialog title={`Turn off ${stopping.name}?`} message="It will stop uploading files." action="Turn off" onConfirm={() => api.updateAgentEnabled(stopping.id, false).then(agents.refresh)} onClose={() => setStopping(null)} />}
    {credentials && <Dialog title={credentials.title} onClose={() => setCredentials(null)}>
      <div className="modal-fields">
        <CopyField label="Agent settings" value={`SPECTARR_AGENT_ID=${credentials.id}\nSPECTARR_AGENT_TOKEN=${credentials.token}`} />
        <p>Add these to the agent on the instrument PC. The token is shown only once.</p>
        <div className="modal-actions"><button type="button" className="button button-primary" onClick={() => setCredentials(null)}>Done</button></div>
      </div>
    </Dialog>}
  </>
}

function AgentDialog({ agent, projects, experiments, onClose, onSaved }: {
  agent?: InstrumentAgent
  projects: Project[]
  experiments: Experiment[]
  onClose: () => void
  onSaved: (created?: { id: string, token: string }) => void
}) {
  const [mode, setMode] = useState<'inbox' | 'direct'>(agent?.destinationMode ?? 'inbox')
  const [projectId, setProjectId] = useState(experiments.find(item => item.id === agent?.destinationExperimentId)?.projectId ?? '')
  const [experimentId, setExperimentId] = useState(agent?.destinationExperimentId ?? '')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const choices = projects.filter(project => !project.systemKey)
  const destination = resolveDestination(projectId, experimentId, choices, experiments)

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    const target = mode === 'direct' ? destination.experimentId : undefined
    setSubmitting(true)
    setError(null)
    try {
      if (agent) {
        await api.updateAgentDestination(agent.id, mode, target)
        onSaved()
      } else {
        const result = await api.registerAgent(String(form.get('name')), target)
        onSaved({ id: result.agent.id, token: result.token })
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save')
      setSubmitting(false)
    }
  }

  return <Dialog title={agent ? `Destination for ${agent.name}` : 'Add instrument PC'} busy={submitting} onClose={onClose}>
    <form onSubmit={event => void save(event)}><fieldset className="modal-fields form-fields" disabled={submitting}>
      {!agent && <label><span>Name</span><input name="name" required autoFocus /></label>}
      <label><span>Send new files to</span><select value={mode} onChange={event => setMode(event.target.value as typeof mode)}><option value="inbox">Inbox</option><option value="direct">An experiment</option></select></label>
      {mode === 'direct' && <>
        <label><span>Project</span><select value={destination.projectId} onChange={event => setProjectId(event.target.value)}>{choices.length === 0 && <option value="">No projects</option>}{choices.map(project => <option value={project.id} key={project.id}>{project.name}</option>)}</select></label>
        <label><span>Experiment</span><select value={destination.experimentId} onChange={event => setExperimentId(event.target.value)}>{destination.available.length === 0 && <option value="">No experiments in this project</option>}{destination.available.map(experiment => <option value={experiment.id} key={experiment.id}>{experiment.name}</option>)}</select></label>
      </>}
    </fieldset>
    {error && <div className="modal-error" role="alert">{error}</div>}
    <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting || (mode === 'direct' && !destination.experimentId)}>{agent ? 'Save' : 'Add'}</button></div></form>
  </Dialog>
}
