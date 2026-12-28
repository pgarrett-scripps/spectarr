import { ChevronDown, ChevronRight, Download, RotateCw, ScanLine } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, Navigate, useParams } from 'react-router-dom'
import { api, downloadArtifact } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { ArtifactLocation } from '../components/ArtifactLocation'
import { ConvertDialog } from '../components/ConvertDialog'
import { formatBytes, JobStatusBadge, ProgressBar, RunStatusBadge } from '../components/Data'
import { JobError } from '../components/JobError'
import { jobLabel } from '../components/jobLabel'
import { ApiErrorBanner, LoadingState, PageHeader } from '../components/Page'
import { RunValuesDialog } from '../components/RunValuesDialog'
import { saveBlob } from '../components/saveBlob'
import { SpectrumExplorer } from '../components/SpectrumExplorer'
import { projectRunsPath, runPath, type RunDetailTab } from '../navigation'
import type { Artifact, Job, Run, RunValue } from '../types'

const runTabs: Array<{ key: RunDetailTab, label: string }> = [
  { key: 'summary', label: 'Overview' },
  { key: 'spectra', label: 'Spectra' },
  { key: 'files', label: 'Files' }
]
const movedTabs: Record<string, RunDetailTab> = { processing: 'files', provenance: 'files' }

export function RunDetail() {
  const auth = useAuth()
  const canProcess = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const { projectId: routeProjectId, runId = '', tab = 'summary' } = useParams()
  const resource = useResource<Run | null>(() => api.run(runId), null, runId, `run:${runId}`)
  const run = resource.data?.id === runId ? resource.data : null
  const poll = useRef(resource.poll)
  poll.current = resource.poll

  const busy = run?.status === 'processing' || (run?.processingJobs ?? []).some(isActive)
  useEffect(() => {
    if (!busy) return
    const timer = window.setInterval(() => {
      if (!document.hidden) poll.current()
    }, 3000)
    return () => window.clearInterval(timer)
  }, [busy, runId])

  if (!run) return <>
    <nav className="breadcrumb" aria-label="Breadcrumb"><Link to="/projects">Projects</Link></nav>
    {resource.error ? <><PageHeader title="Run" /><ApiErrorBanner message={resource.error} onRetry={resource.refresh} /></> : <LoadingState label="Loading run" />}
  </>

  const projectId = run.projectId ?? ''
  const activeTab = runTabs.find(item => item.key === tab)?.key
  const routeMatchesProject = routeProjectId === undefined ? !projectId : routeProjectId === projectId
  if (!activeTab || !routeMatchesProject) return <Navigate to={runPath(run, activeTab ?? movedTabs[tab] ?? 'summary')} replace />

  return <>
    <nav className="breadcrumb" aria-label="Breadcrumb">
      <Link to="/projects">Projects</Link>
      {projectId && <><ChevronRight size={13} aria-hidden="true" /><Link to={projectRunsPath(projectId)}>{run.projectName}</Link></>}
    </nav>
    <div className="run-heading"><h1>{run.name}</h1>{run.status !== 'ready' && <Link to={runPath(run, 'files')}><RunStatusBadge status={run.status} /></Link>}</div>
    <nav className="section-tabs" aria-label="Run sections">
      {runTabs.map(item => <Link key={item.key} to={runPath(run, item.key)} className={item.key === activeTab ? 'active' : ''} aria-current={item.key === activeTab ? 'page' : undefined}>{item.label}</Link>)}
    </nav>
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {activeTab === 'summary' && <RunOverview run={run} canEdit={canProcess} onChanged={resource.refresh} />}
    {activeTab === 'spectra' && <SpectrumExplorer key={run.id} canBuild={canProcess} artifacts={run.artifacts} preferredMsLevel={preferredMsLevel(run)} spectrumCounts={run.extraction?.spectraByMsLevel} chromatogram={run.extraction?.tic} />}
    {activeTab === 'files' && <RunFiles key={run.id} run={run} canProcess={canProcess} onChanged={resource.refresh} />}
  </>
}

/** A factor value such as factor value[disease] often repeats a characteristic. Both get the same label. */
function valueLabel(item: RunValue) {
  const label = item.name ?? item.column.replace(/^(characteristics|comment|factor value)\[(.*)\]$/, '$2')
  return label.charAt(0).toUpperCase() + label.slice(1)
}

const sources = { given: 'You', published: 'SDRF', file: 'File' }

function RunDescription({ run, canEdit, onChanged }: { run: Run, canEdit: boolean, onChanged: () => void }) {
  const [editing, setEditing] = useState(false)
  return <section className="panel">
    <div className="panel-header"><div><h2>Description</h2></div>{canEdit && <button className="button button-secondary button-small" onClick={() => setEditing(true)}>Set values</button>}</div>
    {run.values.length ? <dl className="fact-list">{run.values.map(item => ({ ...item, label: valueLabel(item) })).filter((item, index, all) => all.findIndex(other => other.label === item.label && other.value === item.value) === index).map(item => <div key={item.column}>
      <dt title={item.column}>{item.label}</dt>
      <dd>{item.value}{item.replaces && <small> instead of {item.replaces}</small>}<span className="value-source" title={item.source === 'published' ? run.publishedFile : undefined}>{sources[item.source]}</span></dd>
    </div>)}</dl> : <p className="fact-empty">Nothing known yet</p>}
    {editing && <RunValuesDialog runs={[run]} onClose={() => setEditing(false)} onSaved={() => {
      setEditing(false)
      onChanged()
    }} />}
  </section>
}

function RunOverview({ run, canEdit, onChanged }: { run: Run, canEdit: boolean, onChanged: () => void }) {
  const extraction = run.extraction
  const levels = Object.entries(extraction?.spectraByMsLevel ?? {})
  const about: Fact[] = [
    ['Experiment', known(run.experimentName)],
    ['Dataset', run.dataset && <Link to={`/runs?dataset=${encodeURIComponent(run.dataset)}`}>{run.dataset}</Link>],
    ['Acquired', run.acquiredAt && new Date(run.acquiredAt).toLocaleString()],
    ['Imported', new Date(run.importedAt).toLocaleString()],
    ['Size', formatBytes(run.sizeBytes)]
  ]
  const spectra: Fact[] = [
    ['Spectra', run.spectraCount?.toLocaleString()],
    ...levels.map(([level, count]): Fact => [`MS${level}`, count.toLocaleString()]),
    ['Length', formatDuration(run.durationMinutes)],
    ['m/z range', formatRange(extraction?.mzRange)],
    ['Polarity', extraction?.polarities.join(', ')],
    ['Peak type', extraction?.representation],
    ['Mean peaks per spectrum', extraction?.peakCountMean?.toLocaleString(undefined, { maximumFractionDigits: 0 })],
    ['Collision energy', formatRange(extraction?.collisionEnergyRange)],
    ['Ion mobility', extraction?.ionMobility ? 'Yes' : undefined],
    ['DIA windows', extraction?.diaWindowCount?.toLocaleString()],
    ['Read with', extraction && `${extraction.extractor} ${extraction.extractorVersion}`]
  ]
  return <>
    {extraction?.selectionReason === 'linked_open_format_fallback' && <div className="message-banner">Spectra details come from {extraction.artifactName ?? 'a converted file'}, not the original.</div>}
    {extraction?.warnings.map(warning => <div className="message-banner" key={warning}>{warning}</div>)}
    <div className="fact-panels">
      <RunDescription run={run} canEdit={canEdit} onChanged={onChanged} />
      <div className="fact-column">
      <FactPanel title="Run" facts={about} />
      {extraction ? <FactPanel title="Spectra" facts={spectra} /> : <section className="panel"><div className="panel-header"><div><h2>Spectra</h2></div></div><p className="fact-empty">Not indexed yet. <Link to={runPath(run, 'files')}>Go to files</Link></p></section>}
      </div>
    </div>
  </>
}

type Fact = [label: string, value: ReactNode]

function FactPanel({ title, facts }: { title: string, facts: Fact[] }) {
  return <section className="panel"><div className="panel-header"><div><h2>{title}</h2></div></div><dl className="fact-list">
    {facts.filter(([, value]) => value).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
  </dl></section>
}

function RunFiles({ run, canProcess, onChanged }: { run: Run, canProcess: boolean, onChanged: () => void }) {
  const [open, setOpen] = useState<string | null>(null)
  const [converting, setConverting] = useState(false)
  const [working, setWorking] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const source = [...run.artifacts].reverse().find(artifact => artifact.role === 'source' && artifact.status === 'verified')
  const jobs = (run.processingJobs ?? []).filter(job => isActive(job) || job.status === 'failed')
  const indexing = jobs.some(job => job.kind === 'extract_metadata' && isActive(job))

  const act = async (name: string, action: () => Promise<unknown>) => {
    if (working) return
    setWorking(name)
    setError(null)
    try {
      await action()
      onChanged()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That did not work')
    } finally {
      setWorking(null)
    }
  }

  const download = async (artifact: Artifact) => {
    saveBlob(await downloadArtifact(artifact.id), artifact.name)
  }

  return <>
    {canProcess && source && <div className="list-toolbar"><div className="list-toolbar-end">
      <button className="button button-secondary" disabled={working !== null || indexing} onClick={() => void act('index', () => api.extractArtifact(source.id, Boolean(run.extraction)))}><ScanLine size={16} /> {indexing ? 'Indexing' : run.extraction ? 'Index again' : 'Index spectra'}</button>
      <button className="button button-primary" onClick={() => setConverting(true)}>Convert</button>
    </div></div>}
    {error && <div className="message-banner" role="alert">{error}</div>}
    {jobs.length > 0 && <ul className="run-jobs panel" aria-label="Jobs">{jobs.map(job => <li key={job.id}>
      <div><strong>{jobLabel(job)}</strong>{job.status === 'failed' && (job.error || job.detail) && <JobError text={job.error || job.detail} />}{job.status === 'running' && job.progress > 0 && <ProgressBar value={job.progress} />}</div>
      <JobStatusBadge status={job.status} />
      {canProcess && job.status === 'failed' && <button className="button button-ghost button-small" aria-label={`Retry ${jobLabel(job)}`} disabled={working !== null} onClick={() => void act(job.id, () => api.retryJob(job.id))}><RotateCw size={14} /> Retry</button>}
    </li>)}</ul>}
    <section className="panel table-panel"><div className="table-scroll"><table className="files-table">
      <caption className="sr-only">Files</caption>
      <thead><tr><th scope="col">File</th><th scope="col" className="wide-only">Type</th><th scope="col" className="numeric-cell">Size</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{run.artifacts.map(artifact => <Fragment key={artifact.id}><tr>
        <td><button className="file-toggle" aria-expanded={open === artifact.id} onClick={() => setOpen(open === artifact.id ? null : artifact.id)}>{open === artifact.id ? <ChevronDown size={16} /> : <ChevronRight size={16} />}<span>{artifact.name}</span></button></td>
        <td className="wide-only">{artifact.role === 'source' ? 'Original' : artifact.format}</td>
        <td className="numeric-cell">{formatBytes(artifact.sizeBytes)}</td>
        <td className="row-action">{artifact.status !== 'verified' ? <span className="muted-cell">{unavailable[artifact.status]}</span> : !artifact.isDirectory && <button className="button button-ghost button-small" aria-label={`Download ${artifact.name}`} disabled={working !== null} onClick={() => void act(artifact.id, () => download(artifact))}><Download size={15} /> <span className="wide-only">{working === artifact.id ? 'Downloading' : 'Download'}</span></button>}</td>
      </tr>{open === artifact.id && <tr className="file-detail"><td colSpan={4}><ArtifactLocation artifactId={artifact.id} /></td></tr>}</Fragment>)}</tbody>
    </table></div></section>
    {converting && <ConvertDialog scope={{ scopeType: 'runs', scopeIds: [run.id], label: run.name }} onClose={() => setConverting(false)} onQueued={onChanged} />}
  </>
}

const unavailable: Record<Exclude<Artifact['status'], 'verified'>, string> = {
  generating: 'Being created',
  failed: 'Failed',
  purged: 'Deleted'
}

function isActive(job: Job): boolean {
  return job.status === 'queued' || job.status === 'running'
}

function known(value: string): string | undefined {
  return ['Unknown', 'Unassigned'].includes(value) ? undefined : value
}

function formatRange(range?: [number, number]): string | undefined {
  if (!range) return undefined
  const [low, high] = range.map(value => value.toLocaleString(undefined, { maximumFractionDigits: 2 }))
  return low === high ? low : `${low}–${high}`
}

function formatDuration(minutes?: number): string | undefined {
  if (minutes === undefined) return undefined
  if (minutes < 1) return `${(minutes * 60).toFixed(1).replace(/\.0$/, '')} sec`
  return `${minutes.toFixed(1).replace(/\.0$/, '')} min`
}

function preferredMsLevel(run: Run): number {
  const levels = Object.entries(run.extraction?.spectraByMsLevel ?? {}).filter(([level, count]) => Number(level) > 0 && count > 0).map(([level]) => Number(level))
  return levels.length ? Math.min(...levels) : 1
}
