import { ArrowLeft, RotateCw, Upload, X } from 'lucide-react'
import { DragEvent, FormEvent, KeyboardEvent, useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, type ImportDestination, type ImportProgress } from '../api/client'
import { useResource } from '../api/useResource'
import { formatBytes } from '../components/Data'
import { importKey } from '../components/importKey'
import { LeaveGuard } from '../components/LeaveGuard'
import { LoadingState, PageHeader } from '../components/Page'
import { projectRunsPath } from '../navigation'
import type { Project } from '../types'
import { OnlineImport } from './OnlineImport'

type Source = 'file' | 'path' | 'online'

const sources: { value: Source, label: string }[] = [
  { value: 'file', label: 'Upload' },
  { value: 'path', label: 'Server folder path' },
  { value: 'online', label: 'PRIDE' }
]

type ImportItem = {
  id: string
  sourceName: string
  file?: File
  sourcePath?: string
  runName: string
  sampleName: string
  status: 'queued' | 'importing' | 'complete' | 'failed'
  progress?: ImportProgress
  error?: string
  result?: { id: string, projectId: string }
}

function sourceBase(name: string): string {
  const filename = name.replace(/[\\/]+$/, '').split(/[\\/]/).pop() ?? name
  return filename.replace(/\.(mzml|mzxml|mgf|ms2|msp|raw|wiff|d)(\.gz)?$/i, '').slice(0, 255) || filename
}

export function ImportRun() {
  const [searchParams, setSearchParams] = useSearchParams()
  const projectId = searchParams.get('project') ?? ''
  const project = useResource<Project | null>(() => projectId ? api.project(projectId) : Promise.resolve(null), null, projectId)
  const experiments = useResource(() => projectId ? api.experiments(projectId) : Promise.resolve([]), [], projectId)
  const online = searchParams.get('source') === 'online'
  const [localSource, setLocalSource] = useState<'file' | 'path'>('file')
  const [onlineOpened, setOnlineOpened] = useState(online)
  const source: Source = online ? 'online' : localSource
  const [projectName, setProjectName] = useState('')
  const [experimentName, setExperimentName] = useState('')
  const [sourcePaths, setSourcePaths] = useState('')
  const [items, setItems] = useState<ImportItem[]>([])
  const [sharedSample, setSharedSample] = useState('')
  const [namePattern, setNamePattern] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [renameError, setRenameError] = useState<string | null>(null)
  const [sourceError, setSourceError] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [started, setStarted] = useState(false)
  const destination = useRef<ImportDestination | null>(null)
  const busy = useRef(false)
  const mounted = useRef(true)
  const backPath = projectId ? projectRunsPath(projectId) : '/projects'

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    if (project.data) setProjectName(project.data.name)
  }, [project.data])

  useEffect(() => {
    if (experiments.data[0]) setExperimentName(current => current || experiments.data[0].name)
  }, [experiments.data])

  useEffect(() => {
    // A drop that misses the target would otherwise open the file and lose the list.
    const ignore = (event: Event) => event.preventDefault()
    window.addEventListener('dragover', ignore)
    window.addEventListener('drop', ignore)
    return () => {
      window.removeEventListener('dragover', ignore)
      window.removeEventListener('drop', ignore)
    }
  }, [])

  const chooseSource = (next: Source) => {
    if (next === 'online') setOnlineOpened(true)
    else setLocalSource(next)
    setSourceError(null)
    setSearchParams(current => {
      if (next === 'online') current.set('source', 'online')
      else current.delete('source')
      return current
    }, { replace: true })
  }

  const update = (id: string, changes: Partial<ImportItem>) => {
    if (mounted.current) setItems(current => current.map(item => item.id === id ? { ...item, ...changes } : item))
  }

  const addSources = (sources: { file?: File, sourcePath?: string }[]) => {
    setError(null)
    setSourceError(null)
    setItems(current => {
      const next = [...current]
      for (const source of sources) {
        if (next.some(item => source.file
          ? item.file?.name === source.file.name && item.file.size === source.file.size && item.file.lastModified === source.file.lastModified
          : item.sourcePath === source.sourcePath)) continue
        const sourceName = source.file?.name ?? source.sourcePath ?? ''
        const name = sourceBase(sourceName)
        next.push({ ...source, id: importKey(), sourceName, runName: name, sampleName: name, status: 'queued' })
      }
      return next
    })
  }

  const addFiles = (files: File[]) => {
    const sciex = files.filter(file => /\.wiff(2|\.scan|\.mtd)?$/i.test(file.name))
    addSources(files.filter(file => !sciex.includes(file)).map(file => ({ file })))
    if (sciex.length) setSourceError(`${sciex.map(file => file.name).join(', ')}: SCIEX runs have several files. Use Server folder path or spectarr push.`)
  }

  const drop = (event: DragEvent<HTMLElement>) => {
    event.preventDefault()
    setDragging(false)
    const files = Array.from(event.dataTransfer.files)
    const folders = new Set(Array.from(event.dataTransfer.items ?? [])
      .map(item => item.webkitGetAsEntry?.())
      .filter(entry => entry?.isDirectory)
      .map(entry => entry!.name))
    addFiles(files.filter(file => !folders.has(file.name)))
    if (folders.size) setSourceError(`${[...folders].join(', ')}: folders cannot be uploaded. Use Server folder path.`)
  }

  const applyNames = () => {
    if (/\{(?!name\}|index\})[^}]*\}/.test(namePattern)) {
      setRenameError('Use only {name}, {index} and plain text.')
      return
    }
    setItems(current => current.map((item, index) => ({
      ...item,
      runName: namePattern.trim() ? namePattern.replaceAll('{name}', sourceBase(item.sourceName)).replaceAll('{index}', String(index + 1)) : item.runName,
      sampleName: sharedSample.trim() || item.sampleName
    })))
    setRenameError(null)
    setRenaming(false)
    setNamePattern('')
    setSharedSample('')
  }

  const runQueue = async (candidates: ImportItem[]) => {
    if (busy.current || !candidates.length) return
    if (!projectName.trim() || !experimentName.trim() || candidates.some(item => !item.runName.trim() || !item.sampleName.trim() || item.runName.length > 255 || item.sampleName.length > 255)) {
      setError('Enter a project, experiment, and a run and sample name of up to 255 characters for every item.')
      return
    }
    busy.current = true
    setSubmitting(true)
    setStarted(true)
    setError(null)
    try {
      destination.current ??= await api.prepareImport({ projectId: projectId || undefined, projectName, experimentName })
      for (const item of candidates) {
        if (!mounted.current) break
        update(item.id, { status: 'importing', error: undefined, progress: { phase: 'Preparing run' } })
        try {
          const result = await api.importRun({
            projectName, experimentName, destination: destination.current,
            sampleName: item.sampleName, runName: item.runName,
            file: item.file, sourcePath: item.sourcePath, idempotencyKey: item.id,
            onProgress: progress => update(item.id, { progress })
          })
          update(item.id, { status: 'complete', result, progress: undefined })
        } catch (reason) {
          update(item.id, { status: 'failed', progress: undefined, error: reason instanceof Error ? reason.message : 'Import failed' })
        }
      }
    } catch (reason) {
      if (mounted.current) {
        setError(reason instanceof Error ? reason.message : 'Could not prepare the import destination')
        setStarted(false)
      }
    } finally {
      busy.current = false
      if (mounted.current) setSubmitting(false)
    }
  }

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void runQueue(items.filter(item => item.status === 'queued'))
  }
  const completed = items.filter(item => item.status === 'complete').length
  const failed = items.filter(item => item.status === 'failed').length
  const queued = items.filter(item => item.status === 'queued').length
  const resultProject = items.find(item => item.result)?.result?.projectId

  const loadError = project.error ?? experiments.error
  const renameOnEnter = (event: KeyboardEvent) => {
    if (event.key !== 'Enter') return
    event.preventDefault()
    if (namePattern.trim() || sharedSample.trim()) applyNames()
  }

  return <>
    {submitting && <LeaveGuard title="Leave and stop importing?" />}
    {!submitting && <Link className="back-link" to={backPath}><ArrowLeft size={15} /> {project.data?.name ?? 'Projects'}</Link>}
    <PageHeader title="Import runs" />
    <section className="panel import-panel">
      {!started && <div className="import-source"><div className="segmented" role="group" aria-label="Import from">
        {sources.map(option => <button key={option.value} type="button" onClick={() => chooseSource(option.value)} aria-pressed={source === option.value}>{option.label}</button>)}
      </div></div>}
      {loadError && <div className="message-banner" role="alert">{loadError} <button type="button" onClick={() => {
        project.refresh()
        experiments.refresh()
      }}>Retry</button></div>}
      {(project.loading || experiments.loading) && projectId && !project.data ? <LoadingState label="Loading project" /> : <>
        {onlineOpened && <div hidden={!online}>
          <OnlineImport projectId={projectId} projectName={projectName} experimentName={experimentName} experiments={experiments.data} onProjectName={setProjectName} onExperimentName={setExperimentName} />
        </div>}
        <form onSubmit={submit} hidden={online}>
          {!started && <div className="import-section">
            {source === 'path' ? <div className="import-paths">
              <label><span>Server paths, one per line</span><textarea name="sourcePaths" rows={4} value={sourcePaths} onChange={event => setSourcePaths(event.target.value)} placeholder={'/imports/acquisition.raw\n/imports/acquisition.d'} /></label>
              <button type="button" className="button button-secondary" onClick={() => {
                addSources(sourcePaths.split(/\r?\n/).map(path => path.trim()).filter(Boolean).map(sourcePath => ({ sourcePath })))
                setSourcePaths('')
              }} disabled={!sourcePaths.trim()}>Add paths</button>
            </div> : <label className={`drop-zone${dragging ? ' dragging' : ''}${items.length ? ' compact' : ''}`}
              onDragOver={event => {
                event.preventDefault()
                setDragging(true)
              }}
              onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false) }}
              onDrop={drop}>
              <input name="sourceFiles" className="sr-only" type="file" multiple aria-label="Source files" onChange={event => {
                addFiles(Array.from(event.target.files ?? []))
                event.target.value = ''
              }} />
              <Upload size={items.length ? 18 : 26} aria-hidden="true" />
              <span>Drop files here or <u>browse</u></span>
            </label>}
            {sourceError && <p className="field-error" role="alert">{sourceError}</p>}
          </div>}
          <div className="form-grid import-destination">
            <label><span>Project</span><input name="projectName" required maxLength={255} readOnly={Boolean(project.data) || started} value={projectName} onChange={event => setProjectName(event.target.value)} /></label>
            <label><span>Experiment</span><input name="experimentName" required maxLength={255} readOnly={started} list={projectId ? 'project-experiments' : undefined} value={experimentName} onChange={event => setExperimentName(event.target.value)} />{projectId && <datalist id="project-experiments">{experiments.data.map(experiment => <option value={experiment.name} key={experiment.id} />)}</datalist>}</label>
          </div>
          {items.length > 0 && <div className="import-files">
            <div className="list-toolbar">
              <strong role="status">{started ? `${completed} of ${items.length} imported${failed ? `, ${failed} failed` : ''}${queued ? `, ${queued} waiting` : ''}` : `${items.length} ${items.length === 1 ? 'file' : 'files'}`}</strong>
              {!started && <div className="list-toolbar-end"><button type="button" className="button button-secondary button-small" onClick={() => {
                setRenaming(current => !current)
                setRenameError(null)
              }} aria-expanded={renaming}>Rename all</button></div>}
            </div>
            {!started && renaming && <div className="import-rename">
              <label><span>Run names</span><input name="namePattern" autoFocus value={namePattern} maxLength={255} onChange={event => setNamePattern(event.target.value)} onKeyDown={renameOnEnter} placeholder="Keep current names" /><small>{'{name}'} is the filename, {'{index}'} its number</small></label>
              <label><span>Sample for every run</span><input name="sharedSample" value={sharedSample} maxLength={255} onChange={event => setSharedSample(event.target.value)} onKeyDown={renameOnEnter} placeholder="Keep current samples" /></label>
              <button type="button" className="button button-secondary" onClick={applyNames} disabled={!namePattern.trim() && !sharedSample.trim()}>Apply</button>
              {renameError && <p className="field-error" role="alert">{renameError}</p>}
            </div>}
            <div className="table-scroll"><table className="import-table">
              <thead><tr><th>File</th><th>Run name</th><th>Sample</th>{started && <th>Status</th>}<th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>{items.map((item, index) => <tr key={item.id}>
                <td><strong title={item.sourceName}>{item.sourceName}</strong>{item.file && <small>{formatBytes(item.file.size)}</small>}</td>
                <td><input name={`run-${item.id}`} aria-label={`Run name ${index + 1}`} required maxLength={255} readOnly={started} value={item.runName} onChange={event => update(item.id, { runName: event.target.value })} /></td>
                <td><input name={`sample-${item.id}`} aria-label={`Sample ${index + 1}`} required maxLength={255} readOnly={started} value={item.sampleName} onChange={event => update(item.id, { sampleName: event.target.value })} /></td>
                {started && <td className="import-status">
                  {item.status === 'queued' && <span className="muted-cell">Waiting</span>}
                  {item.status === 'complete' && <span className="batch-import-complete">Imported</span>}
                  {item.status === 'failed' && <span className="batch-import-error">Failed: {item.error}</span>}
                  {item.status === 'importing' && <><span>{item.progress?.phase ?? 'Importing'}{item.progress?.percent !== undefined ? ` ${item.progress.percent}%` : ''}</span><progress aria-label={`Import progress for ${item.sourceName}`} max={100} value={item.progress?.percent} /></>}
                </td>}
                <td className="import-row-action">
                  {!started && <button type="button" className="icon-button" onClick={() => setItems(current => current.filter(row => row.id !== item.id))} aria-label={`Remove ${item.sourceName}`}><X size={16} /></button>}
                  {item.status === 'failed' && <button type="button" className="button button-secondary button-small" onClick={() => void runQueue([item])} aria-label={`Retry ${item.runName}`} disabled={submitting}><RotateCw size={14} /> Retry</button>}
                  {item.result && <Link className="button button-secondary button-small" to={`/projects/${item.result.projectId}/runs/${item.result.id}`} aria-label={`Open ${item.runName}`} onClick={event => { if (submitting) event.preventDefault() }} aria-disabled={submitting}>Open</Link>}
                </td>
              </tr>)}</tbody>
            </table></div>
          </div>}
          {error && <p className="field-error import-error" role="alert">{error}</p>}
          <div className="import-actions">
            {!submitting && <Link className="button button-secondary" to={resultProject ? projectRunsPath(resultProject) : backPath}>{resultProject ? 'View project runs' : 'Cancel'}</Link>}
            {!submitting && started && queued === 0 && <button type="button" className="button button-secondary" onClick={() => {
              setItems([])
              setStarted(false)
              destination.current = null
              setError(null)
            }}>New batch</button>}
            {failed > 0 && <button type="button" className="button button-secondary" onClick={() => void runQueue(items.filter(item => item.status === 'failed'))} disabled={submitting}><RotateCw size={16} /> Retry failed ({failed})</button>}
            {(queued > 0 || !started) && <button type="submit" className="button button-primary" disabled={submitting || !queued || Boolean(loadError)}>{submitting ? 'Importing' : queued ? `Import ${queued} ${queued === 1 ? 'run' : 'runs'}` : 'Import'}</button>}
          </div>
        </form>
      </>}
    </section>
  </>
}
