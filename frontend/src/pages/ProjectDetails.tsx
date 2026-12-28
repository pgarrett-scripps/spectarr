import { useState, type FormEvent } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { LeaveGuard } from '../components/LeaveGuard'
import { ApiErrorBanner, LoadingState } from '../components/Page'
import { ProjectHeader } from '../components/ProjectHeader'
import type { Project } from '../types'

export function ProjectDetails() {
  const { projectId = '' } = useParams()
  const resource = useResource<Project | null>(() => api.project(projectId), null, projectId)
  return <>
    <ProjectHeader projectId={projectId} name={resource.data?.name} active="details" />
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {!resource.data && !resource.error && <LoadingState label="Loading project" />}
    {resource.data && <DetailsForm key={resource.data.id} project={resource.data} onSaved={resource.refresh} />}
  </>
}

function DetailsForm({ project, onSaved }: { project: Project, onSaved: () => void }) {
  const auth = useAuth()
  const canEdit = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const [saved, setSaved] = useState({ name: project.name, description: project.description ?? '' })
  const [form, setForm] = useState(saved)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')
  const dirty = form.name !== saved.name || form.description !== saved.description

  const change = (values: Partial<typeof form>) => {
    setForm(current => ({ ...current, ...values }))
    setDone(false)
  }
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy || !canEdit) return
    const values = { ...form, name: form.name.trim() }
    setBusy(true)
    setError('')
    try {
      await api.updateProject(project.id, values)
      setSaved(values)
      // Anything typed while the request was running stays in the form.
      setForm(current => current === form ? values : current)
      setDone(true)
      onSaved()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save the project')
    } finally {
      setBusy(false)
    }
  }

  return <section className="panel">
    {dirty && <LeaveGuard title="Leave without saving?" />}
    <form className="metadata-form" onSubmit={event => void save(event)}>
      <label><span>Project name</span><input name="name" required maxLength={255} value={form.name} onChange={event => change({ name: event.target.value })} readOnly={!canEdit} /></label>
      <label><span>Description</span><textarea name="description" rows={3} value={form.description} onChange={event => change({ description: event.target.value })} readOnly={!canEdit} /></label>
      {error && <p className="field-error" role="alert">{error}</p>}
      {canEdit && <div className="metadata-save">
        <span role="status">{dirty ? 'Unsaved changes' : done ? 'Saved' : ''}</span>
        <button type="submit" className="button button-primary" disabled={busy || !dirty || !form.name.trim()}>{busy ? 'Saving' : 'Save'}</button>
      </div>}
    </form>
  </section>
}
