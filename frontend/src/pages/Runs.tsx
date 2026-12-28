import { Download, FileOutput, FolderInput, Plus, Search, Tags, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api, type RunPage } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { ConvertDialog, type ConvertScope } from '../components/ConvertDialog'
import { formatBytes, formatRelativeDate, RunStatusBadge } from '../components/Data'
import { DeleteExperimentDialog } from '../components/DeleteExperimentDialog'
import { MoveRunsDialog } from '../components/MoveRunsDialog'
import { ApiErrorBanner, EmptyState, LoadingState, PageHeader } from '../components/Page'
import { Pager } from '../components/Pager'
import { ProjectHeader } from '../components/ProjectHeader'
import { RunValuesDialog } from '../components/RunValuesDialog'
import { saveBlob } from '../components/saveBlob'
import { SdrfDialog } from '../components/SdrfDialog'
import { importRunPath, runPath } from '../navigation'
import type { Project, Run } from '../types'

const PAGE_SIZE = 50

export function Runs({ inbox = false }: { inbox?: boolean }) {
  const { projectId = '' } = useParams()
  // Each list keeps its own search, page and selection.
  return <RunList key={inbox ? 'inbox' : projectId} projectId={projectId} inbox={inbox} />
}

const describe = (run: Run) => ['organism', 'tissue', 'disease'].flatMap(name => run.about[name] ?? []).join(', ')

function RunList({ projectId, inbox }: { projectId: string, inbox: boolean }) {
  const project = useResource<Project | null>(() => projectId ? api.project(projectId) : Promise.resolve(null), null, projectId, `project:${projectId}`)
  const experiments = useResource(() => projectId ? api.experiments(projectId) : Promise.resolve([]), [], projectId, `experiments:${projectId}`)
  const auth = useAuth()
  const canEdit = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const query = searchParams.get('q') ?? ''
  const experimentId = projectId ? searchParams.get('experiment') ?? '' : ''
  const instrument = searchParams.get('instrument') ?? ''
  const method = searchParams.get('method') ?? ''
  const dataset = searchParams.get('dataset') ?? ''
  const [draft, setDraft] = useState(query)
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<Map<string, Run>>(new Map())
  const [describing, setDescribing] = useState(false)
  const [sdrf, setSdrf] = useState(false)
  const [moving, setMoving] = useState<string[] | null>(null)
  const [converting, setConverting] = useState<ConvertScope | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)

  const filters = { projectId, experimentId, query, instrument, method, dataset, assignmentStatus: inbox ? 'needs_assignment' : undefined }
  const filterKey = JSON.stringify(filters)
  const [lastFilterKey, setLastFilterKey] = useState(filterKey)
  if (lastFilterKey !== filterKey) {
    setLastFilterKey(filterKey)
    setOffset(0)
    setSelected(new Map())
  }
  const resource = useResource<RunPage | null>(
    () => api.runPage({ ...filters, offset, limit: PAGE_SIZE }),
    null,
    `${filterKey}:${offset}`,
    `runs:${filterKey}:${offset}`
  )
  // Keep the last rows on screen while the next result loads.
  const shown = useRef<RunPage | null>(null)
  if (resource.data) shown.current = resource.data
  const page = resource.data ?? shown.current
  const poll = useRef(resource.poll)
  poll.current = resource.poll

  const setParameter = useRef<(name: string, value: string) => void>(() => undefined)
  setParameter.current = (name, value) => {
    const next = new URLSearchParams(searchParams)
    if (value) next.set(name, value)
    else next.delete(name)
    setSearchParams(next, { replace: true })
  }

  // Typing updates the address after a pause; the global search updates this field.
  const written = useRef(query)
  useEffect(() => {
    if (query !== written.current) setDraft(query)
    written.current = query
  }, [query])
  useEffect(() => {
    const value = draft.trim()
    if (value === written.current) return
    const timer = window.setTimeout(() => {
      written.current = value
      setParameter.current('q', value)
    }, 250)
    return () => window.clearTimeout(timer)
  }, [draft])

  const runs = page?.items ?? []
  const processing = runs.some(run => run.status === 'processing')
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) poll.current()
    }, processing ? 5000 : 30000)
    return () => window.clearInterval(timer)
  }, [processing])

  useEffect(() => {
    if (resource.data && resource.data.items.length === 0 && offset > 0) setOffset(0)
  }, [resource.data, offset])

  const experiment = experiments.data.find(item => item.id === experimentId)
  useEffect(() => {
    if (experimentId && !experiments.loading && !experiments.error && !experiment) setParameter.current('experiment', '')
  }, [experiment, experimentId, experiments.error, experiments.loading])

  const selectedRuns = [...selected.values()]
  const pageSelected = runs.length > 0 && runs.every(run => selected.has(run.id))
  const showInstrument = runs.some(run => run.instrument !== 'Unknown')
  const showMethod = runs.some(run => run.acquisitionMethod)
  const choices = [
    { name: 'instrument', label: 'Instrument', all: 'All instruments', value: instrument, options: page?.instruments ?? [] },
    { name: 'method', label: 'Method', all: 'All methods', value: method, options: page?.methods ?? [] },
    { name: 'dataset', label: 'Dataset', all: 'All datasets', value: dataset, options: page?.datasets ?? [] }
  ].filter(choice => choice.options.length > 1 || choice.value)
  const showGroup = !projectId || (experiments.data.length > 1 && !experimentId)
  const hasFilters = Boolean(query || experimentId || instrument || method || dataset)
  const clearFilters = () => {
    written.current = ''
    setDraft('')
    setSearchParams({}, { replace: true })
  }
  const toggle = (run: Run) => setSelected(current => {
    const next = new Map(current)
    if (!next.delete(run.id)) next.set(run.id, run)
    return next
  })
  const select = (runs: Run[]) => setSelected(new Map(runs.map(run => [run.id, run])))
  const currentFilter = useRef(filterKey)
  currentFilter.current = filterKey
  const selectAll = async () => {
    setExporting(true)
    setExportError(null)
    try {
      const found = await api.runs(filters)
      // The list can show other runs by now.
      if (currentFilter.current === filterKey) select(found)
    } catch (reason) {
      setExportError(reason instanceof Error ? reason.message : 'Could not select all runs')
    } finally {
      setExporting(false)
    }
  }
  const convertAll = () => setConverting(experiment
    ? { scopeType: 'experiments', scopeIds: [experiment.id], label: `All runs in ${experiment.name}` }
    : { scopeType: 'project', scopeIds: [projectId], label: `All runs in ${project.data?.name ?? 'this project'}` })

  const exportCsv = async () => {
    setExporting(true)
    setExportError(null)
    try {
      const runs = await api.runs(filters)
      const quote = (value: string | number) => `"${String(value).replaceAll('"', '""')}"`
      const rows = [
        ['Run', 'Project', 'Experiment', 'Dataset', 'Sample', 'Organism', 'Tissue', 'Disease', 'Condition', 'Instrument', 'Method', 'Source', 'Bytes', 'Acquired', 'Imported'],
        ...runs.map(run => [run.name, run.projectName, run.experimentName, run.dataset ?? '', ...['sample', 'organism', 'tissue', 'disease', 'condition'].map(name => run.about[name] ?? ''), run.instrument, run.acquisitionMethod ?? '', run.sourceFormat, run.sizeBytes, run.acquiredAt ?? '', run.importedAt])
      ]
      saveBlob(new Blob([rows.map(row => row.map(quote).join(',')).join('\n')], { type: 'text/csv' }), 'spectarr-runs.csv')
    } catch (reason) {
      setExportError(reason instanceof Error ? reason.message : 'Could not export runs')
    } finally {
      setExporting(false)
    }
  }

  const importLink = !inbox && canEdit ? <Link className="button button-primary" to={importRunPath(projectId || undefined)}><Plus size={16} /> Import runs</Link> : undefined

  return <>
    {projectId
      ? <ProjectHeader projectId={projectId} name={project.data?.name} active="runs" actions={importLink} />
      : <PageHeader title={inbox ? 'Inbox' : 'All runs'} actions={importLink} />}
    {exportError && <div className="message-banner" role="alert">{exportError}</div>}
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {project.error && <ApiErrorBanner message={project.error} onRetry={project.refresh} />}
    {experiments.error && <ApiErrorBanner message={experiments.error} onRetry={experiments.refresh} />}
    <div className="list-toolbar">
      <label className="table-search"><Search size={16} aria-hidden="true" /><input value={draft} onChange={event => setDraft(event.target.value)} placeholder="Name, organism, tissue" aria-label="Search runs" /></label>
      {experiments.data.length > 1 && <select className="toolbar-select" aria-label="Experiment" value={experimentId} onChange={event => setParameter.current('experiment', event.target.value)}>
        <option value="">All experiments</option>
        {experiments.data.map(item => <option key={item.id} value={item.id}>{item.name}{page ? ` (${page.experimentCounts[item.id] ?? 0})` : ''}</option>)}
      </select>}
      {choices.map(choice => <select key={choice.name} className="toolbar-select" aria-label={choice.label} value={choice.value} onChange={event => setParameter.current(choice.name, event.target.value)}>
        <option value="">{choice.all}</option>
        {(choice.options.includes(choice.value) || !choice.value ? choice.options : [choice.value, ...choice.options]).map(option => <option key={option}>{option}</option>)}
      </select>)}
      <div className="list-toolbar-end">{selectedRuns.length > 0 ? <>
        <span className="selection-count" role="status">{selectedRuns.length} selected</span>
        {page && pageSelected && selectedRuns.length < page.total && <button className="button button-ghost" disabled={exporting} onClick={() => void selectAll()}>Select all {page.total}</button>}
        <button className="button button-secondary" onClick={() => setDescribing(true)}><Tags size={16} /> Set values</button>
        <button className="button button-secondary" onClick={() => setSdrf(true)}><Download size={16} /> SDRF</button>
        {!inbox && <button className="button button-secondary" onClick={() => setConverting({ scopeType: 'runs', scopeIds: selectedRuns.map(run => run.id), label: selectedRuns.length === 1 ? selectedRuns[0].name : `${selectedRuns.length} selected runs` })}><FileOutput size={16} /> Convert</button>}
        <button className={inbox ? 'button button-primary' : 'button button-secondary'} onClick={() => setMoving(selectedRuns.map(run => run.id))}><FolderInput size={16} /> Move</button>
      </> : <>
        {experiment && !experiment.intakeAgentId && auth.user?.role === 'admin' && <button className="button button-ghost" onClick={() => setDeleting(true)}><Trash2 size={16} /> Delete experiment</button>}
        {projectId && canEdit && !query && !instrument && !method && !dataset && runs.length > 0 && <button className="button button-secondary" onClick={convertAll}><FileOutput size={16} /> Convert all</button>}
        {!inbox && runs.length > 0 && <>
          <button className="button button-secondary" onClick={() => setSdrf(true)}><Download size={16} /> SDRF</button>
          <button className="button button-secondary" disabled={exporting} onClick={() => void exportCsv()}><Download size={16} /> CSV</button>
        </>}
      </>}</div>
    </div>
    {!page && !resource.error && <LoadingState label="Loading runs" />}
    {page && runs.length === 0 && !resource.loading && (hasFilters
      ? <EmptyState title="No matching runs" action="Clear filters" onAction={clearFilters} />
      : <EmptyState title={inbox ? 'Inbox is empty' : 'No runs yet'} action="Import runs" onAction={!inbox && canEdit ? () => navigate(importRunPath(projectId || undefined)) : undefined} />)}
    {page && runs.length > 0 && <section className="panel table-panel">
      <div className="table-scroll" role="region" aria-label="Runs table" tabIndex={0}><table className="runs-table" aria-busy={!resource.data}>
        <caption className="sr-only">Runs</caption>
        <thead><tr>
          {canEdit && <th className="select-column"><input type="checkbox" name="selectAllRuns" aria-label="Select all runs on this page" checked={pageSelected} onChange={() => select(pageSelected ? [] : runs)} /></th>}
          <th scope="col">Run</th>
          {showGroup && <th scope="col" className="wide-only">{projectId ? 'Experiment' : inbox ? 'From' : 'Project'}</th>}
          {showInstrument && <th scope="col" className="wide-only">Instrument</th>}
          {showMethod && <th scope="col" className="wide-only">Method</th>}
          <th scope="col" className="wide-only">Format</th>
          <th scope="col" className="numeric-cell">Size</th>
          <th scope="col" className="wide-only">Imported</th>
        </tr></thead>
        <tbody>{runs.map(run => <tr key={run.id}>
          {canEdit && <td className="select-column"><input type="checkbox" aria-label={`Select ${run.name}`} checked={selected.has(run.id)} onChange={() => toggle(run)} /></td>}
          <td className="run-cell"><Link className="row-link" to={runPath(run)}>{run.name}</Link>{run.status !== 'ready' && <RunStatusBadge status={run.status} />}{describe(run) && <small>{describe(run)}</small>}</td>
          {showGroup && <td className="wide-only">{projectId || inbox ? run.experimentName : run.projectName}</td>}
          {showInstrument && <td className="wide-only">{run.instrument === 'Unknown' ? '' : run.instrument}</td>}
          {showMethod && <td className="wide-only">{run.acquisitionMethod}</td>}
          <td className="wide-only">{run.sourceFormat}</td>
          <td className="numeric-cell">{formatBytes(run.sizeBytes)}</td>
          <td className="muted-cell wide-only"><time dateTime={run.importedAt} title={new Date(run.importedAt).toLocaleString()}>{formatRelativeDate(run.importedAt)}</time></td>
        </tr>)}</tbody>
      </table></div>
      <Pager offset={offset} pageSize={PAGE_SIZE} total={page.total} label="runs" onChange={value => {
        setOffset(value)
        setSelected(new Map())
      }} />
    </section>}
    {moving && <MoveRunsDialog runIds={moving} onClose={() => setMoving(null)} onMoved={() => {
      setMoving(null)
      setSelected(new Map())
      resource.refresh()
    }} />}
    {describing && <RunValuesDialog runs={selectedRuns} onClose={() => setDescribing(false)} onSaved={() => {
      setDescribing(false)
      setSelected(new Map())
      resource.refresh()
    }} />}
    {sdrf && <SdrfDialog filename={`${dataset || project.data?.name || 'spectarr'}.sdrf.tsv`} onClose={() => setSdrf(false)} loadRunIds={async () => (selectedRuns.length ? selectedRuns : await api.runs(filters)).map(run => run.id)} />}
    {converting && <ConvertDialog scope={converting} onClose={() => setConverting(null)} onQueued={resource.refresh} />}
    {deleting && experiment && <DeleteExperimentDialog experiment={experiment} onClose={() => setDeleting(false)} onDeleted={() => {
      setDeleting(false)
      setParameter.current('experiment', '')
      experiments.refresh()
      resource.refresh()
    }} />}
  </>
}
