import { CheckCircle2, Circle, Download, FileUp, Save, X } from 'lucide-react'
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { formatBytes } from '../components/Data'
import { LeaveGuard } from '../components/LeaveGuard'
import { ApiErrorBanner, LoadingState, Panel } from '../components/Page'
import { ProjectHeader } from '../components/ProjectHeader'
import { SdrfEditor, type SdrfCell } from '../components/SdrfEditor'
import { sdrfLabel } from '../components/sdrfLabel'
import { saveBlob } from '../saveBlob'
import type { Experiment, Project, SdrfDocument, SdrfTemplate, SdrfValidationReport, SubmissionPreview } from '../types'

const MESSAGE_LIMIT = 50
const lines = (value: unknown): string => Array.isArray(value) ? value.join('\n') : ''
const text = (value: unknown): string => typeof value === 'string' ? value : ''
const list = (value: string): string[] => value.split(/\r?\n/).map(item => item.trim()).filter(Boolean)
const TEMPLATE_COLUMN = 'comment[sdrf template]'
const isSampleColumn = (column: string) => column.trim().toLowerCase().startsWith('characteristics[')
const isTemplate = (column: string) => column.trim().toLowerCase() === TEMPLATE_COLUMN
const reason = (cause: unknown) => cause instanceof Error ? cause.message : 'Something went wrong'
const plural = (count: number, word: string) => `${count.toLocaleString()} ${word}${count === 1 ? '' : 's'}`

function detailValues(project: Project) {
  return {
    name: project.name,
    description: project.description ?? '',
    keywords: lines(project.metadata.keywords),
    contacts: lines(project.metadata.contacts),
    publications: lines(project.metadata.publications),
    funding: lines(project.metadata.funding),
    license: text(project.metadata.license),
    repository: text(project.metadata.repository),
    embargoDate: text(project.metadata.embargo_date)
  }
}
type Details = ReturnType<typeof detailValues>
const sameDetails = (left: Details, right: Details) => (Object.keys(left) as Array<keyof Details>).every(key => left[key] === right[key])

export function ProjectMetadata() {
  const { projectId = '' } = useParams()
  return <ProjectMetadataEditor key={projectId} projectId={projectId} />
}

function ProjectMetadataEditor({ projectId }: { projectId: string }) {
  const auth = useAuth()
  const canEdit = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const [project, setProject] = useState<Project>()
  const [error, setError] = useState('')
  const [detailsDirty, setDetailsDirty] = useState(false)
  const [tableDirty, setTableDirty] = useState(false)
  const [preview, setPreview] = useState<SubmissionPreview>()
  const [previewError, setPreviewError] = useState('')

  const load = useCallback(async () => {
    setError('')
    try {
      setProject(await api.project(projectId))
    } catch (cause) {
      setError(reason(cause))
    }
  }, [projectId])
  const loadPreview = useCallback(async () => {
    try {
      setPreview(await api.submissionPreview(projectId))
      setPreviewError('')
    } catch (cause) {
      setPreviewError(reason(cause))
    }
  }, [projectId])
  useEffect(() => {
    void load()
    void loadPreview()
  }, [load, loadPreview])

  return <>
    {(detailsDirty || tableDirty) && <LeaveGuard title="Leave without saving?" />}
    <ProjectHeader projectId={projectId} name={project?.name ?? ''} active="metadata" />
    {error && <ApiErrorBanner message={error} onRetry={() => void load()} />}
    {!project && !error && <LoadingState label="Loading metadata" />}
    {project && <div className="metadata-stack">
      <ProjectDetails project={project} canEdit={canEdit} onSaved={setProject} onDirty={setDetailsDirty} />
      <SampleTable project={project} canEdit={canEdit} dirty={tableDirty} setDirty={setTableDirty} onChanged={loadPreview} />
      <Submission project={project} preview={preview} error={previewError} detailsDirty={detailsDirty} tableDirty={tableDirty} onRetry={() => void loadPreview()} />
    </div>}
  </>
}

function ProjectDetails({ project, canEdit, onSaved, onDirty }: { project: Project, canEdit: boolean, onSaved: (project: Project) => void, onDirty: (dirty: boolean) => void }) {
  const [saved, setSaved] = useState(() => detailValues(project))
  const [form, setForm] = useState(saved)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')
  const dirty = !sameDetails(form, saved)
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const change = (values: Partial<Details>) => {
    setForm(current => ({ ...current, ...values }))
    setDone(false)
  }
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy || !canEdit) return
    const sent = form
    setBusy(true)
    setError('')
    try {
      const updated = await api.updateProject(project.id, {
        name: sent.name.trim(),
        description: sent.description,
        metadata: {
          ...project.metadata,
          keywords: list(sent.keywords),
          contacts: list(sent.contacts),
          publications: list(sent.publications),
          funding: list(sent.funding),
          license: sent.license || null,
          repository: sent.repository || null,
          embargo_date: sent.embargoDate || null
        }
      })
      const values = detailValues(updated)
      setSaved(values)
      // Anything typed while the request was running stays in the form.
      setForm(current => sameDetails(current, sent) ? values : current)
      setDone(true)
      onSaved(updated)
    } catch (cause) {
      setError(reason(cause))
    } finally {
      setBusy(false)
    }
  }

  return <Panel title="Project details">
    <form className="metadata-form" onSubmit={event => void save(event)}>
      <label><span>Project name</span><input name="name" required value={form.name} onChange={event => change({ name: event.target.value })} readOnly={!canEdit} /></label>
      <label><span>Description</span><textarea name="description" rows={3} value={form.description} onChange={event => change({ description: event.target.value })} readOnly={!canEdit} /></label>
      <details>
        <summary>Publication details</summary>
        <div className="metadata-grid">
          <label><span>Keywords, one per line</span><textarea name="keywords" rows={3} value={form.keywords} onChange={event => change({ keywords: event.target.value })} readOnly={!canEdit} /></label>
          <label><span>Contacts, one per line</span><textarea name="contacts" rows={3} value={form.contacts} onChange={event => change({ contacts: event.target.value })} readOnly={!canEdit} /></label>
          <label><span>Publications or DOIs, one per line</span><textarea name="publications" rows={3} value={form.publications} onChange={event => change({ publications: event.target.value })} readOnly={!canEdit} /></label>
          <label><span>Funding, one per line</span><textarea name="funding" rows={3} value={form.funding} onChange={event => change({ funding: event.target.value })} readOnly={!canEdit} /></label>
          <label><span>Repository</span><input name="repository" value={form.repository} onChange={event => change({ repository: event.target.value })} placeholder="PRIDE, MassIVE, Panorama Public" readOnly={!canEdit} /></label>
          <label><span>License</span><input name="license" value={form.license} onChange={event => change({ license: event.target.value })} placeholder="CC BY 4.0" readOnly={!canEdit} /></label>
          <label><span>Embargo date</span><input name="embargo" type="date" value={form.embargoDate} onChange={event => change({ embargoDate: event.target.value })} readOnly={!canEdit} /></label>
        </div>
      </details>
      {error && <p className="field-error" role="alert">{error}</p>}
      {canEdit && <div className="metadata-save">
        <span role="status">{dirty ? 'Unsaved changes' : done ? 'Saved' : ''}</span>
        <button type="submit" className="button button-primary" disabled={busy || !dirty || !form.name.trim()}>{busy ? 'Saving' : 'Save details'}</button>
      </div>}
    </form>
  </Panel>
}

function SampleTable({ project, canEdit, dirty, setDirty, onChanged }: {
  project: Project, canEdit: boolean, dirty: boolean, setDirty: (dirty: boolean) => void, onChanged: () => Promise<void>
}) {
  const upload = useRef<HTMLInputElement>(null)
  const running = useRef(false)
  const [document, setDocument] = useState<SdrfDocument>()
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [experimentId, setExperimentId] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [templates, setTemplates] = useState<SdrfTemplate[]>([])
  const [validation, setValidation] = useState<SdrfValidationReport>()
  const [ontology, setOntology] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [focus, setFocus] = useState<SdrfCell>()
  const [version, setVersion] = useState(0)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const value = await api.projectSdrf(project.id, experimentId)
      setDocument(value)
      setValidation(value.validationReport)
      setFocus(undefined)
      setVersion(current => current + 1)
    } catch (cause) {
      setLoadError(reason(cause))
    } finally {
      setLoading(false)
    }
  }, [project.id, experimentId])
  useEffect(() => { void load() }, [load])
  useEffect(() => {
    api.sdrfTemplates().then(setTemplates).catch(() => setTemplates([]))
    api.experiments(project.id).then(setExperiments).catch(() => setExperiments([]))
  }, [project.id])

  // Only one table operation runs at a time. Rejects so that a dialog can show the error itself.
  const exclusive = async (label: string, work: () => Promise<string>) => {
    if (running.current) return
    running.current = true
    setBusy(label)
    setError('')
    setNotice('')
    try {
      setNotice(await work())
    } finally {
      running.current = false
      setBusy('')
    }
  }
  const perform = (label: string, work: () => Promise<string>) => {
    exclusive(label, work).catch(cause => setError(reason(cause)))
  }

  const saveTable = async () => {
    if (!document || !dirty) return
    setDocument(await api.saveProjectSdrf(project.id, document, experimentId))
    setDirty(false)
  }
  const importFile = (file: File) => perform('Importing', async () => {
    await saveTable()
    const result = await api.importProjectSdrf(project.id, file, experimentId)
    setDocument(result.document)
    setValidation(undefined)
    setFocus(undefined)
    setVersion(current => current + 1)
    await onChanged()
    return `${result.matchedRows.toLocaleString()} of ${plural(result.rowCount, 'row')} matched a file`
  })
  const forgetImport = (id: string) => perform('Removing', async () => {
    await api.deleteSdrfImport(project.id, id)
    setDocument(current => current && { ...current, imports: current.imports.filter(item => item.id !== id) })
    return ''
  })
  const save = () => perform('Saving', async () => {
    await saveTable()
    await onChanged()
    return 'Sample table saved'
  })
  const validate = () => perform('Validating', async () => {
    await saveTable()
    const report = await api.validateProjectSdrf(project.id, ontology, experimentId)
    setValidation(report)
    setDocument(current => current && { ...current, status: report.valid ? 'valid' : 'invalid', validationReport: report })
    await onChanged()
    return report.valid ? 'SDRF validation passed' : ''
  })
  const exportTable = () => perform('Exporting', async () => {
    const changed = dirty
    await saveTable()
    saveBlob(await api.downloadProjectSdrf(project.id, experimentId), document?.filename ?? 'samples.sdrf.tsv')
    if (changed) await onChanged()
    return ''
  })

  const updateDraft = (change: (current: SdrfDocument) => SdrfDocument) => {
    setDocument(current => current && { ...change(current), status: 'draft' })
    setDirty(true)
    setNotice('')
  }
  // Adding, removing or renaming moves the positions that validation messages point to.
  const updateShape = (change: (current: SdrfDocument) => SdrfDocument) => {
    updateDraft(change)
    setValidation(undefined)
  }
  const editCell = (rowIndex: number, columnIndex: number, value: string) => {
    updateDraft(current => {
      // Rows of one sample share what describes the sample.
      const sampleId = isSampleColumn(current.columns[columnIndex]) ? current.rows[rowIndex].sampleId : undefined
      return {
        ...current,
        rows: current.rows.map((row, index) => index === rowIndex || (sampleId && row.sampleId === sampleId) ? { ...row, values: row.values.map((cell, position) => position === columnIndex ? value : cell) } : row)
      }
    })
    setValidation(current => {
      const messages = current?.messages.filter(message => message.row !== rowIndex || message.column !== columnIndex) ?? []
      return current && !current.valid && messages.length ? { ...current, messages } : undefined
    })
  }
  const fillColumn = (column: number, value: string, rows: number[]) => {
    const chosen = new Set(rows)
    updateDraft(current => {
      const shared = isSampleColumn(current.columns[column])
      const samples = new Set(shared ? rows.flatMap(index => current.rows[index].sampleId ?? []) : [])
      return { ...current, rows: current.rows.map((row, index) => chosen.has(index) || (row.sampleId && samples.has(row.sampleId)) ? { ...row, values: row.values.map((cell, position) => position === column ? value : cell) } : row) }
    })
    setValidation(undefined)
  }
  const toggleTemplate = (name: string) => updateShape(current => {
    const names = current.templates.includes(name) ? current.templates.filter(value => value !== name) : [...current.templates, name]
    if (names.length === 0) return current
    const kept = current.columns.flatMap((column, index) => isTemplate(column) ? [] : [index])
    return {
      ...current,
      templates: names,
      columns: [...kept.map(index => current.columns[index]), ...names.map(() => TEMPLATE_COLUMN)],
      rows: current.rows.map(row => ({ ...row, values: [...kept.map(index => row.values[index]), ...names] }))
    }
  })

  const messages = [...(validation?.messages ?? [])].sort((left, right) => Number(right.severity === 'error') - Number(left.severity === 'error'))
  const errors = messages.filter(message => message.severity === 'error').length
  const state = !document ? '' : dirty ? 'Unsaved changes' : document.status === 'valid' ? 'Valid' : document.status === 'invalid' ? 'Has errors' : 'Not validated'
  const locked = Boolean(busy)

  return <Panel title="Samples">
    <div className="sdrf-panel-body">
      {(document || !loading) && !loadError && <div className="sdrf-commands">
        {experiments.length > 1 && <select className="toolbar-select" aria-label="Experiment" value={experimentId} disabled={locked || dirty} title={dirty ? 'Save the table first' : undefined} onChange={event => {
          setNotice('')
          setExperimentId(event.target.value)
        }}><option value="">All experiments</option>{experiments.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}
        {document && <span className="sdrf-summary-line"><span>{plural(document.rows.length, 'row')}</span><strong className={dirty ? 'is-unsaved' : document.status === 'invalid' ? 'is-invalid' : ''}>{state}</strong></span>}
        {canEdit && <div className="sdrf-command-group">
          <input name="sdrf" ref={upload} type="file" accept=".tsv,.txt,text/tab-separated-values" aria-label="SDRF file" hidden onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) importFile(file)
          }} />
          <button className="button button-secondary" onClick={() => upload.current?.click()} disabled={locked}><FileUp size={15} /> Import SDRF</button>
        </div>}
        {document && document.rows.length > 0 && <div className="sdrf-command-group">
          {canEdit && <button className="button button-secondary" onClick={validate} disabled={locked}>Validate</button>}
          <button className="button button-secondary" onClick={exportTable} disabled={locked}><Download size={15} /> Export</button>
          {canEdit && <button className="button button-primary" onClick={save} disabled={locked || !dirty}><Save size={15} /> Save table</button>}
        </div>}
      </div>}
      <p className="sdrf-notice" role="status">{busy || notice}</p>
      {error && <p className="field-error" role="alert">{error}</p>}
      {loadError && <ApiErrorBanner message={loadError} onRetry={() => void load()} />}
      {loading && !document && <LoadingState label="Loading samples" />}
      {document && document.imports.length > 0 && <ul className="sdrf-imports" aria-label="Imported SDRF files">{document.imports.map(item => <li key={item.id}>
        <strong>{item.filename}</strong> <span>{item.matchedRows.toLocaleString()} of {plural(item.rowCount, 'row')} matched{item.matchedRows < item.rowCount ? `, ${(item.rowCount - item.matchedRows).toLocaleString()} waiting for files` : ''}</span>
        {canEdit && <button type="button" className="icon-button" disabled={locked} onClick={() => forgetImport(item.id)} aria-label={`Remove ${item.filename} from the list`} title="Remove from the list. Runs keep their values."><X size={14} /></button>}
      </li>)}</ul>}
      {document && document.rows.length === 0 && <p className="import-none">No runs yet</p>}
      {document && document.rows.length > 0 && <>
        {messages.length > 0 && <section className="sdrf-problems" aria-label="Validation messages">
          <h3>{[errors > 0 && plural(errors, 'error'), messages.length > errors && plural(messages.length - errors, 'warning')].filter(Boolean).join(', ')}{document.status === 'draft' && ' at the last check'}</h3>
          <ul>{messages.slice(0, MESSAGE_LIMIT).map((message, index) => {
            const column = message.column === undefined ? undefined : document.columns[message.column]
            const place = [message.row !== undefined && `Row ${message.row + 1}`, column && sdrfLabel(column)].filter(Boolean).join(', ')
            return <li key={index} className={message.severity === 'error' ? 'is-error' : ''}>{message.row === undefined
              ? <span>{place && <strong>{place}</strong>} {message.message}</span>
              : <button type="button" onClick={() => setFocus({ row: message.row ?? 0, column: message.column })}><strong>{place}</strong> {message.message}</button>}</li>
          })}</ul>
          {messages.length > MESSAGE_LIMIT && <p>{(messages.length - MESSAGE_LIMIT).toLocaleString()} more</p>}
        </section>}
        <SdrfEditor key={version} document={document} validation={validation} readOnly={!canEdit} disabled={locked} focus={focus} editCell={editCell}
          editColumn={(column, value) => updateShape(current => ({ ...current, columns: current.columns.map((name, index) => index === column ? value : name) }))}
          addColumn={name => updateShape(current => ({ ...current, columns: [...current.columns, name], rows: current.rows.map(row => ({ ...row, values: [...row.values, 'not available'] })) }))}
          removeColumn={column => updateShape(current => ({ ...current, columns: current.columns.filter((_, index) => index !== column), rows: current.rows.map(row => ({ ...row, values: row.values.filter((_, index) => index !== column) })) }))}
          fillColumn={fillColumn}
          addSample={index => updateShape(current => ({ ...current, rows: [...current.rows.slice(0, index + 1), newSampleRow(current, index), ...current.rows.slice(index + 1)] }))}
          removeRow={row => updateShape(current => ({ ...current, rows: current.rows.filter((_, index) => index !== row).map((value, position) => ({ ...value, position })) }))} />
        {canEdit && <details className="sdrf-options"><summary>Validation options</summary>
          <fieldset disabled={locked}><legend>Templates</legend>{templates.map(template => {
            const name = `${template.name} ${template.version}`
            return <label key={name} className="check-field"><input name={name} type="checkbox" checked={document.templates.includes(name)} onChange={() => toggleTemplate(name)} /><span>{template.name}</span></label>
          })}</fieldset>
          <label className="check-field"><input name="ontology" type="checkbox" checked={ontology} onChange={event => setOntology(event.target.checked)} /><span>Check ontology terms</span></label>
        </details>}
      </>}
    </div>
  </Panel>
}

// Another sample in the same run, as in a TMT experiment. Only the values of the run carry over.
function newSampleRow(document: SdrfDocument, index: number) {
  const row = document.rows[index]
  const values = document.columns.map((column, position) => {
    const name = column.trim().toLowerCase()
    if (name === 'source name' || name === 'comment[label]') return ''
    return name.startsWith('characteristics[') || name.startsWith('factor value[') ? 'not available' : row.values[position]
  })
  return { position: index + 1, runId: row.runId, values }
}

function Submission({ project, preview, error, detailsDirty, tableDirty, onRetry }: {
  project: Project, preview?: SubmissionPreview, error: string, detailsDirty: boolean, tableDirty: boolean, onRetry: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const download = async () => {
    setBusy(true)
    setFailure('')
    try {
      saveBlob(await api.downloadSubmission(project.id), `${project.name}-repository-submission.zip`)
    } catch (cause) {
      setFailure(reason(cause))
    } finally {
      setBusy(false)
    }
  }
  if (error) return <Panel title="Submission"><div className="submission-body"><ApiErrorBanner message={error} onRetry={onRetry} /></div></Panel>
  if (!preview) return null
  const saved = !detailsDirty && !tableDirty
  const checks = [
    { done: preview.sourceCount > 0, label: preview.sourceCount > 0 ? `${plural(preview.sourceCount, 'source file')}${preview.derivativeCount ? `, ${plural(preview.derivativeCount, 'converted file')}` : ''}, ${formatBytes(preview.totalBytes)}` : 'Add a source file' },
    { done: preview.sdrfStatus === 'valid', label: preview.sdrfStatus === 'valid' ? 'Sample table is valid' : 'Validate the table of all experiments' }
  ]
  if (preview.unmappedRows > 0) checks.push({ done: false, label: `${plural(preview.unmappedRows, 'row')} without a file` })
  if (!saved) checks.push({ done: false, label: 'Save your changes' })
  return <Panel title="Submission">
    <div className="submission-body">
      <ul className="submission-checks">{checks.map(check => <li key={check.label} className={check.done ? 'is-done' : ''}>{check.done ? <CheckCircle2 size={17} aria-label="Done" /> : <Circle size={17} aria-label="To do" />}<span>{check.label}</span></li>)}</ul>
      {failure && <p className="field-error" role="alert">{failure}</p>}
      <button className="button button-primary" onClick={() => void download()} disabled={busy || !saved || !preview.ready}><Download size={15} /> {busy ? 'Preparing package' : 'Download package'}</button>
    </div>
  </Panel>
}
