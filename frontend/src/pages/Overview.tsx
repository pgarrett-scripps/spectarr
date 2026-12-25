import { ArrowRight, CircleAlert, Inbox, Plus } from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { formatBytes, formatRelativeDate, RunStatusBadge } from '../components/Data'
import { ApiErrorBanner, EmptyState, LoadingState, PageHeader, Panel } from '../components/Page'
import { importRunPath, projectRunsPath, runPath } from '../navigation'
import type { OverviewData } from '../types'

export function Overview() {
  const resource = useResource<OverviewData | null>(api.overview, null, undefined, 'overview')
  const auth = useAuth()
  const canImport = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const data = resource.data
  const spectarrBytes = data?.storage.reduce((sum, item) => sum + item.usedBytes, 0) ?? 0
  const failed = data?.attention.failedJobs ?? 0
  const unassigned = data?.attention.unassignedRuns ?? 0

  return <>
    <PageHeader title="Overview" actions={canImport ? <Link className="button button-primary" to={importRunPath()}><Plus size={16} /> Import runs</Link> : undefined} />
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {!data && !resource.error && <LoadingState label="Loading overview" />}
    {data && <>
      {(failed > 0 || unassigned > 0) && <ul className="attention-list" aria-label="Needs attention">
        {failed > 0 && <li><Link to="/jobs?show=failed"><CircleAlert size={17} aria-hidden="true" /><span>{failed.toLocaleString()} failed {failed === 1 ? 'job' : 'jobs'}</span><ArrowRight size={15} aria-hidden="true" /></Link></li>}
        {unassigned > 0 && <li><Link to="/inbox"><Inbox size={17} aria-hidden="true" /><span>{unassigned.toLocaleString()} {unassigned === 1 ? 'run needs' : 'runs need'} a project</span><ArrowRight size={15} aria-hidden="true" /></Link></li>}
      </ul>}
      <ul className="overview-counts" aria-label="Library">
        <li><Link to="/runs"><strong>{data.stats.runs.toLocaleString()}</strong><span>{data.stats.runs === 1 ? 'Run' : 'Runs'}</span></Link></li>
        <li><Link to="/jobs?show=active"><strong>{data.health.queueDepth.toLocaleString()}</strong><span>Active {data.health.queueDepth === 1 ? 'job' : 'jobs'}</span></Link></li>
        <li><Link to="/storage"><strong>{formatBytes(spectarrBytes)}</strong><span>Stored</span></Link></li>
      </ul>
      {data.runs.length === 0 ? <EmptyState title="No runs yet" /> : <Panel title="Latest runs" className="table-panel" actions={<Link className="text-link" to="/runs">All runs <ArrowRight size={14} /></Link>}>
        <div className="table-scroll" role="region" aria-label="Latest runs table" tabIndex={0}><table className="recent-runs-table">
          <caption className="sr-only">Latest runs</caption>
          <thead><tr><th scope="col">Run</th><th scope="col" className="wide-only">Project</th><th scope="col">Status</th><th scope="col" className="wide-only">Added</th></tr></thead>
          <tbody>{data.runs.map(run => <tr key={run.id}>
            <td className="run-cell"><Link className="row-link" to={runPath(run)}>{run.name}</Link></td>
            <td className="wide-only">{run.projectId ? <Link className="quiet-link" to={projectRunsPath(run.projectId)}>{run.projectName}</Link> : run.projectName}</td>
            <td><RunStatusBadge status={run.status} /></td>
            <td className="muted-cell wide-only"><time dateTime={run.importedAt} title={new Date(run.importedAt).toLocaleString()}>{formatRelativeDate(run.importedAt)}</time></td>
          </tr>)}</tbody>
        </table></div>
      </Panel>}
    </>}
  </>
}
