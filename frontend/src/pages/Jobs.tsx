import { Ban, RotateCw, Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { formatRelativeDate, JobStatusBadge, ProgressBar } from '../components/Data'
import { JobError } from '../components/JobError'
import { jobLabel } from '../components/jobLabel'
import { ApiErrorBanner, EmptyState, LoadingState, PageHeader } from '../components/Page'
import { Pager } from '../components/Pager'
import { runPath } from '../navigation'
import type { Job, JobGroup, JobPage } from '../types'

const PAGE_SIZE = 50
const filters: Array<{ value: JobGroup | '', label: string }> = [
  { value: '', label: 'All' },
  { value: 'active', label: 'Active' },
  { value: 'failed', label: 'Failed' },
  { value: 'finished', label: 'Finished' }
]
const emptyMessage: Record<JobGroup | '', string> = {
  '': 'No jobs yet',
  active: 'Nothing is running',
  failed: 'No failed jobs',
  finished: 'No finished jobs'
}

export function Jobs() {
  const auth = useAuth()
  const canManage = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const [parameters, setParameters] = useSearchParams()
  const requested = parameters.get('show')
  const group = filters.find(filter => filter.value === requested)?.value ?? ''
  const [draft, setDraft] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [working, setWorking] = useState(false)
  const [confirmingCancel, setConfirmingCancel] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const resource = useResource<JobPage | null>(
    () => api.jobPage({ group: group || undefined, search: search || undefined, offset, limit: PAGE_SIZE }),
    null,
    `${group}|${search}|${offset}`
  )
  // Keep the last rows on screen while a new filter loads.
  const shown = useRef<JobPage | null>(null)
  if (resource.data) shown.current = resource.data
  const page = resource.data ?? shown.current
  const refresh = useRef(resource.refresh)
  refresh.current = resource.refresh

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearch(draft.trim())
      setOffset(0)
    }, 250)
    return () => window.clearTimeout(timer)
  }, [draft])

  const active = (page?.counts.active ?? 0) > 0
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh.current()
    }, active ? 3000 : 15000)
    return () => window.clearInterval(timer)
  }, [active])

  // Rows can move to another group while the last page is open.
  useEffect(() => {
    if (resource.data && resource.data.items.length === 0 && offset > 0) setOffset(0)
  }, [resource.data, offset])

  const run = async (action: () => Promise<unknown>) => {
    if (working) return
    setWorking(true)
    setError(null)
    try {
      await action()
      resource.refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not update the job')
    } finally {
      setWorking(false)
    }
  }

  const count = (value: JobGroup | '') => page
    ? value ? page.counts[value] : page.counts.active + page.counts.failed + page.counts.finished
    : undefined
  const queued = page ? page.counts.active - page.counts.running : 0

  return <>
    <PageHeader title="Jobs" />
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {error && <div className="message-banner" role="alert">{error}</div>}
    <div className="list-toolbar">
      <div className="segmented" role="group" aria-label="Show">
        {filters.map(filter => <button key={filter.value} aria-pressed={group === filter.value} onClick={() => {
          setOffset(0)
          setConfirmingCancel(false)
          setParameters(filter.value ? { show: filter.value } : {}, { replace: true })
        }}>{filter.label}{count(filter.value) !== undefined && <span>{count(filter.value)?.toLocaleString()}</span>}</button>)}
      </div>
      <label className="table-search"><Search size={16} aria-hidden="true" /><input value={draft} onChange={event => setDraft(event.target.value)} aria-label="Search jobs by run" placeholder="Run name" /></label>
      <div className="list-toolbar-end">
        {canManage && group === 'failed' && (page?.counts.failed ?? 0) > 0 && <button className="button button-secondary" disabled={working} onClick={() => void run(api.retryFailedJobs)}><RotateCw size={15} /> Retry all failed</button>}
        {canManage && group === 'active' && queued > 0 && !confirmingCancel && <button className="button button-secondary" disabled={working} onClick={() => setConfirmingCancel(true)}><Ban size={15} /> Cancel all queued</button>}
        {canManage && group === 'active' && queued > 0 && confirmingCancel && <>
          <button className="button button-danger" disabled={working} onClick={() => void run(api.cancelQueuedJobs).then(() => setConfirmingCancel(false))}>Cancel {queued.toLocaleString()} queued {queued === 1 ? 'job' : 'jobs'}</button>
          <button className="button button-ghost" disabled={working} onClick={() => setConfirmingCancel(false)}>Keep them</button>
        </>}
      </div>
    </div>
    {!page && !resource.error && <LoadingState label="Loading jobs" />}
    {page && page.items.length === 0 && <EmptyState title={search ? 'No matching jobs' : emptyMessage[group]} />}
    {page && page.items.length > 0 && <section className="panel table-panel">
      <div className="table-scroll" role="region" aria-label="Jobs table" tabIndex={0}><table className="jobs-table">
        <caption className="sr-only">Jobs</caption>
        <thead><tr><th scope="col">Run</th><th scope="col" className="wide-only">Job</th><th scope="col">Status</th><th scope="col" className="wide-only">Added</th>{canManage && <th scope="col"><span className="sr-only">Actions</span></th>}</tr></thead>
        <tbody>{page.items.map(job => <tr key={job.id}>
          <td className="run-cell"><JobRun job={job} /><small className="phone-only">{jobLabel(job)}</small>{job.error && job.status === 'failed' && <JobError text={job.error} />}</td>
          <td className="wide-only">{jobLabel(job)}</td>
          <td><JobStatusBadge status={job.status} />{job.status === 'running' && job.progress > 0 && <ProgressBar value={job.progress} />}</td>
          <td className="muted-cell wide-only"><time dateTime={job.createdAt} title={new Date(job.createdAt).toLocaleString()}>{formatRelativeDate(job.createdAt)}</time></td>
          {canManage && <td className="row-action">
            {job.status === 'queued' && <button className="button button-ghost button-small" disabled={working} aria-label={`Cancel ${jobLabel(job)} for ${job.runName}`} onClick={() => void run(() => api.cancelQueuedJob(job.id))}>Cancel</button>}
            {['failed', 'cancelled'].includes(job.status) && <button className="button button-ghost button-small" disabled={working} aria-label={`Retry ${jobLabel(job)} for ${job.runName}`} onClick={() => void run(() => api.retryJob(job.id))}>Retry</button>}
          </td>}
        </tr>)}</tbody>
      </table></div>
      <Pager offset={offset} pageSize={PAGE_SIZE} total={page.total} label="jobs" onChange={setOffset} />
    </section>}
  </>
}

function JobRun({ job }: { job: Job }) {
  if (!job.runId) return <span>{job.runName}</span>
  return <Link className="row-link" to={runPath({ id: job.runId, projectId: job.projectId ?? '' })}>{job.runName}</Link>
}
