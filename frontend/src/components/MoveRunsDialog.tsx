import { useMemo, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { Dialog } from './Dialog'

interface MoveRunsDialogProps {
  runIds: string[]
  onClose: () => void
  onMoved: () => void
}

export function MoveRunsDialog({ runIds, onClose, onMoved }: MoveRunsDialogProps) {
  const projects = useResource(api.projects, [])
  const experiments = useResource(() => api.experiments(), [])
  const destinationProjects = useMemo(
    () => projects.data.filter(project => !project.systemKey),
    [projects.data]
  )
  const [projectId, setProjectId] = useState('')
  const [experimentId, setExperimentId] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const selectedProjectId = projectId || destinationProjects[0]?.id || ''
  const projectExperiments = experiments.data.filter(experiment => experiment.projectId === selectedProjectId)
  const selectedExperimentId = experimentId && projectExperiments.some(item => item.id === experimentId)
    ? experimentId
    : projectExperiments[0]?.id || ''

  const move = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    if (!selectedExperimentId) {
      setError('Choose a destination experiment')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      await api.assignRuns(runIds, selectedExperimentId)
      onMoved()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not move the selected runs')
    } finally {
      setSubmitting(false)
    }
  }

  return <Dialog title={`Move ${runIds.length === 1 ? 'run' : `${runIds.length} runs`}`} busy={submitting} onClose={onClose}>
    {(projects.error || experiments.error) && <div className="modal-error" role="alert">{projects.error ?? experiments.error}<button className="button button-secondary" onClick={() => { projects.refresh()
      experiments.refresh() }}>Retry</button></div>}
    {projects.loading || experiments.loading ? <p>Loading destinations</p> : destinationProjects.length === 0 ? <div className="modal-fields"><p>There is no project to move to yet.</p><div className="modal-actions"><Link className="button button-primary" to="/projects" onClick={onClose}>Go to projects</Link></div></div> : <form onSubmit={event => void move(event)}>
      <fieldset className="modal-fields form-fields" disabled={submitting}>
        <label><span>Project</span><select aria-label="Destination project" value={selectedProjectId} onChange={event => {
          setProjectId(event.target.value)
          setExperimentId('')
        }}>{destinationProjects.map(project => <option value={project.id} key={project.id}>{project.name}</option>)}</select></label>
        <label><span>Experiment</span><select aria-label="Destination experiment" value={selectedExperimentId} onChange={event => setExperimentId(event.target.value)} required>{projectExperiments.length === 0 && <option value="">No experiments in this project</option>}{projectExperiments.map(experiment => <option value={experiment.id} key={experiment.id}>{experiment.name}</option>)}</select></label>
      </fieldset>
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting || !selectedExperimentId}>{submitting ? 'Moving' : runIds.length === 1 ? 'Move run' : 'Move runs'}</button></div>
    </form>}
  </Dialog>
}
