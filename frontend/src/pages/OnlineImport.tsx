import { ExternalLink, Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { remoteApi, type RemoteImport, type RemoteSelection, type RepositoryDataset, type RepositoryFile, type RepositorySdrf } from '../api/remote'
import { formatBytes } from '../components/Data'
import { importKey } from '../components/importKey'
import { Pager } from '../components/Pager'
import type { Experiment } from '../types'

const downloadsPerPage = 25
const filters = [['all', 'All'], ['raw', 'RAW'], ['open', 'Open formats']] as const
const stateLabels: Record<RemoteImport['state'], string> = {
  queued: 'Waiting', downloading: 'Downloading', verifying: 'Checking', registering: 'Importing',
  succeeded: 'Imported', failed: 'Failed', cancelled: 'Canceled'
}
const message = (error: unknown) => error instanceof Error ? error.message : 'Repository request failed'

function defaultSelection(file: RepositoryFile): RemoteSelection {
  const name = file.filename.replace(/\.(raw|mzml|mzxml|mgf|ms2)(\.gz)?$/i, '').slice(0, 255)
  return { file_id: file.id, run_name: name, sample_name: name }
}

export function OnlineImport({ projectId, projectName, experimentName, experiments, onProjectName, onExperimentName }: {
  projectId: string, projectName: string, experimentName: string, experiments: Experiment[]
  onProjectName: (name: string) => void, onExperimentName: (name: string) => void
}) {
  const [accession, setAccession] = useState('')
  const [dataset, setDataset] = useState<RepositoryDataset | null>(null)
  const [selection, setSelection] = useState<Record<string, RemoteSelection>>({})
  const [filter, setFilter] = useState<'all' | 'raw' | 'open'>('all')
  const [search, setSearch] = useState('')
  const [visibleLimit, setVisibleLimit] = useState(100)
  const [sdrf, setSdrf] = useState<RepositorySdrf | null>(null)
  const [sdrfId, setSdrfId] = useState('')
  const [includeSdrf, setIncludeSdrf] = useState(true)
  const [sdrfError, setSdrfError] = useState<string | null>(null)
  const [items, setItems] = useState<RemoteImport[]>([])
  const [error, setError] = useState<string | null>(null)
  const [pollError, setPollError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [enqueueError, setEnqueueError] = useState<string | null>(null)
  const [finding, setFinding] = useState(false)
  const [sdrfLoading, setSdrfLoading] = useState(false)
  const [queueing, setQueueing] = useState(false)
  const [acting, setActing] = useState<string[]>([])
  const [downloadOffset, setDownloadOffset] = useState(0)
  const [notice, setNotice] = useState('')
  const sdrfRequest = useRef(0)
  const attempt = useRef({ signature: '', key: '' })

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const refresh = async () => {
      try {
        const result = await remoteApi.list(projectId || undefined)
        if (active) { setItems(result) }
        if (active) { setPollError(null) }
      } catch (reason) {
        if (active) setPollError(message(reason))
      } finally {
        if (active) timer = setTimeout(() => void refresh(), 2000)
      }
    }
    void refresh()
    return () => { active = false
      clearTimeout(timer)
    }
  }, [projectId])

  const loadSdrf = async (accession: string, fileId: string) => {
    const current = ++sdrfRequest.current
    setSdrfId(fileId)
    setSdrf(null)
    setSdrfError(null)
    setSdrfLoading(true)
    try {
      const loaded = await remoteApi.sdrf(accession, fileId)
      if (current === sdrfRequest.current) setSdrf(loaded)
    } catch (reason) {
      if (current === sdrfRequest.current) setSdrfError(message(reason))
    } finally {
      if (current === sdrfRequest.current) setSdrfLoading(false)
    }
  }
  const lookup = async () => {
    if (finding) return
    sdrfRequest.current += 1
    setSdrfLoading(false)
    setFinding(true)
    setError(null)
    setEnqueueError(null)
    setNotice('')
    setDataset(null)
    setSelection({})
    setSearch('')
    setFilter('all')
    setVisibleLimit(100)
    setSdrf(null)
    setSdrfId('')
    setSdrfError(null)
    setIncludeSdrf(true)
    try {
      const found = await remoteApi.lookup(accession, projectId || undefined)
      setDataset(found)
      const available = found.files.find(file => file.is_sdrf)
      if (available) void loadSdrf(found.accession, available.id)
    }
    catch (reason) { setError(message(reason)) }
    finally { setFinding(false) }
  }
  const enqueue = async () => {
    if (!dataset) return
    setQueueing(true)
    setEnqueueError(null)
    setNotice('')
    try {
      const destination = await api.prepareImport({ projectId: projectId || undefined, projectName, experimentName })
      const files = Object.values(selection)
      const selectedSdrf = includeSdrf && sdrf ? { file_id: sdrf.file_id, sha256: sdrf.sha256 } : undefined
      const signature = JSON.stringify([dataset.accession, destination.experimentId, files, selectedSdrf])
      if (attempt.current.signature !== signature) attempt.current = { signature, key: importKey() }
      const created = await remoteApi.enqueue(dataset.accession, destination.experimentId, files, attempt.current.key, selectedSdrf)
      setItems(current => [...created, ...current.filter(item => !created.some(row => row.id === item.id))])
      setSelection({})
      setDownloadOffset(0)
      setNotice(`${created.length} ${created.length === 1 ? 'download' : 'downloads'} queued`)
    } catch (reason) { setEnqueueError(message(reason)) }
    finally { setQueueing(false) }
  }
  const action = async (id: string, kind: 'cancel' | 'retry') => {
    setActing(current => [...current, id])
    setActionError(null)
    try {
      const result = await remoteApi.action(id, kind)
      setItems(current => current.map(item => item.id === id ? result : item))
    } catch (reason) { setActionError(message(reason)) }
    finally { setActing(current => current.filter(value => value !== id)) }
  }
  const matchingFiles = dataset?.files.filter(file => file.filename.toLowerCase().includes(search.trim().toLowerCase()) &&
    (filter === 'all' || (filter === 'raw' ? file.category === 'RAW' : file.supported && file.category !== 'RAW'))) ?? []
  const files = matchingFiles.slice(0, visibleLimit)
  const selectableMatches = matchingFiles.filter(file => file.supported)
  const newMatches = selectableMatches.filter(file => !selection[file.id])
  const exceedsLimit = Object.keys(selection).length + newMatches.length > 500
  const atSelectionLimit = Object.keys(selection).length >= 500
  const hasMatchingSelection = matchingFiles.some(file => selection[file.id])
  const selectMatching = () => setSelection(current => {
    const next = { ...current }
    for (const file of selectableMatches) {
      if (!next[file.id] && Object.keys(next).length < 500) next[file.id] = defaultSelection(file)
    }
    return next
  })
  const clearMatching = () => setSelection(current => {
    const next = { ...current }
    for (const file of matchingFiles) delete next[file.id]
    return next
  })
  const selectedBytes = dataset?.files.reduce((total, file) => total + (selection[file.id] ? file.byte_size : 0), 0) ?? 0
  const sampleNames = (fileId: string) => {
    if (!includeSdrf || !sdrf) return []
    const column = sdrf.columns.findIndex(name => name.toLowerCase() === 'source name')
    return [...new Set((sdrf.mappings[fileId] ?? []).map(index => sdrf.rows[index][column]))]
  }
  const updateName = (id: string, key: 'run_name' | 'sample_name', value: string) => setSelection(current => ({ ...current, [id]: { ...current[id], [key]: value } }))

  const selectedCount = Object.keys(selection).length
  const allSelected = selectableMatches.length > 0 && !newMatches.length
  const toggleMatching = () => allSelected || exceedsLimit ? clearMatching() : selectMatching()
  const sdrfFiles = dataset?.files.filter(file => file.is_sdrf) ?? []
  const visibleOffset = downloadOffset < items.length ? downloadOffset : 0

  return <>
    <form className="import-section" onSubmit={event => {
      event.preventDefault()
      void lookup()
    }}>
      <div className="repository-find">
        <label><span>PRIDE accession or project URL</span><input name="accession" required maxLength={2048} readOnly={finding} value={accession} onChange={event => setAccession(event.target.value)} placeholder="PXD000001" /></label>
        <button type="submit" className="button button-secondary" disabled={finding || !accession.trim()}>{finding ? 'Finding' : 'Find'}</button>
      </div>
      {error && <p className="field-error" role="alert">{error}</p>}
    </form>
    {dataset && <form onSubmit={event => {
      event.preventDefault()
      void enqueue()
    }}>
      <div className="import-section repository-dataset">
        <h2><a href={dataset.url} target="_blank" rel="noreferrer">{dataset.title} <ExternalLink size={14} aria-hidden="true" /></a></h2>
        <p className="muted-cell">{[dataset.accession, dataset.doi && `DOI ${dataset.doi}`, dataset.license].filter(Boolean).join(' · ')}</p>
      </div>
      <div className="form-grid import-destination">
        <label><span>Project</span><input name="projectName" required maxLength={255} readOnly={Boolean(projectId) || queueing} value={projectName} onChange={event => onProjectName(event.target.value)} /></label>
        <label><span>Experiment</span><input name="experimentName" required maxLength={255} readOnly={queueing} list="online-experiments" value={experimentName} onChange={event => onExperimentName(event.target.value)} /><datalist id="online-experiments">{experiments.map(item => <option key={item.id} value={item.name} />)}</datalist></label>
      </div>
      <div className="import-files">
        <div className="list-toolbar">
          <label className="table-search"><Search size={16} aria-hidden="true" /><span className="sr-only">Search files</span><input name="fileSearch" type="search" value={search} placeholder="Search files" onKeyDown={event => { if (event.key === 'Enter') event.preventDefault() }} onChange={event => {
            setSearch(event.target.value)
            setVisibleLimit(100)
          }} /></label>
          <div className="segmented" role="group" aria-label="File type">{filters.map(([value, label]) => <button key={value} type="button" onClick={() => {
            setFilter(value)
            setVisibleLimit(100)
          }} aria-pressed={filter === value}>{label}</button>)}</div>
        </div>
        {matchingFiles.length === 0 ? <p className="import-none">No matching files</p> : <div className="table-scroll"><table className="import-table repository-files">
          <thead><tr>
            <th><input name="selectMatching" type="checkbox" aria-label="Select all matching files" ref={node => { if (node) node.indeterminate = hasMatchingSelection && !allSelected }} checked={allSelected} disabled={queueing || !selectableMatches.length || exceedsLimit && !hasMatchingSelection} onChange={toggleMatching} /></th>
            <th>File</th><th>Size</th><th>Run name</th><th>Sample</th>
          </tr></thead>
          <tbody>{files.map(file => <tr key={file.id} className={file.supported ? undefined : 'unsupported'}>
            <td><input name="selectFile" type="checkbox" aria-label={`Select ${file.filename}`} disabled={queueing || !file.supported || !selection[file.id] && atSelectionLimit} checked={Boolean(selection[file.id])} onChange={event => {
              const checked = event.target.checked
              setSelection(current => {
                const next = { ...current }
                if (checked) next[file.id] = defaultSelection(file)
                else delete next[file.id]
                return next
              })
            }} /></td>
            <td><strong title={file.filename}>{file.filename}</strong>{(file.reason || file.previously_imported) && <small>{file.reason ?? 'Already in this project'}</small>}</td>
            <td>{formatBytes(file.byte_size)}</td>
            <td>{selection[file.id] && <input name="runName" required maxLength={255} readOnly={queueing} aria-label={`Run name for ${file.filename}`} value={selection[file.id].run_name} onChange={event => updateName(file.id, 'run_name', event.target.value)} />}</td>
            <td>{selection[file.id] && (sampleNames(file.id).length ? <span>{sampleNames(file.id).join(', ')}</span> : <input name="sampleName" required maxLength={255} readOnly={queueing} aria-label={`Sample for ${file.filename}`} value={selection[file.id].sample_name} onChange={event => updateName(file.id, 'sample_name', event.target.value)} />)}</td>
          </tr>)}</tbody>
        </table></div>}
        {files.length < matchingFiles.length && <div className="import-more"><button type="button" className="button button-ghost button-small" onClick={() => setVisibleLimit(current => current + 100)}>Show 100 more</button><span className="muted-cell">{files.length} of {matchingFiles.length}</span></div>}
      </div>
      {(sdrfFiles.length > 0 || dataset.sdrf_warning) && <div className="import-section repository-samples">
        {dataset.sdrf_warning && <p>{dataset.sdrf_warning}</p>}
        {sdrfFiles.length > 1 && <label><span>Sample table</span><select name="sdrfFile" value={sdrfId} disabled={queueing} onChange={event => void loadSdrf(dataset.accession, event.target.value)}>{sdrfFiles.map(file => <option key={file.id} value={file.id}>{file.filename}</option>)}</select></label>}
        {sdrfLoading && <p className="muted-cell" role="status">Loading sample names</p>}
        {sdrfError && <p className="field-error" role="alert">{sdrfError} <button type="button" className="button button-secondary button-small" onClick={() => void loadSdrf(dataset.accession, sdrfId)}>Retry</button></p>}
        {sdrf && <>
          <label className="check-field"><input name="includeSdrf" type="checkbox" checked={includeSdrf} disabled={queueing} onChange={event => setIncludeSdrf(event.target.checked)} /><span>Use sample names from {sdrf.filename}</span></label>
          {includeSdrf && sdrf.warnings.map(warning => <p key={warning}>{warning}</p>)}
          <details><summary>Preview {sdrf.rows.length} {sdrf.rows.length === 1 ? 'row' : 'rows'}</summary><div className="table-scroll repository-preview"><table><thead><tr>{sdrf.columns.map((column, index) => <th key={index}>{column}</th>)}</tr></thead><tbody>{sdrf.rows.slice(0, 10).map((row, index) => <tr key={index}>{row.map((value, column) => <td key={column}>{value}</td>)}</tr>)}</tbody></table></div>{sdrf.rows.length > 10 && <p className="muted-cell">First 10 rows</p>}</details>
        </>}
      </div>}
      {enqueueError && <p className="field-error import-error" role="alert">{enqueueError}</p>}
      <div className="import-actions repository-submit">
        <span className={selectedBytes > dataset.free_bytes ? 'batch-import-error' : 'muted-cell'}>
          {selectedCount} selected, {formatBytes(selectedBytes)} of {formatBytes(dataset.free_bytes)} free on the server{(exceedsLimit || atSelectionLimit) && '. 500 files at most'}
        </span>
        {selectedCount > 0 && <button type="button" className="button button-ghost button-small" onClick={() => setSelection({})} disabled={queueing}>Clear selection</button>}
        <button type="submit" className="button button-primary" disabled={queueing || sdrfLoading || !selectedCount || selectedCount > 500}>{queueing ? 'Starting' : selectedCount ? `Download ${selectedCount} ${selectedCount === 1 ? 'file' : 'files'}` : 'Download'}</button>
      </div>
      {notice && <p className="import-notice" role="status">{notice}</p>}
    </form>}
    {pollError && <p className="field-error import-error" role="alert">Could not update downloads: {pollError}</p>}
    {items.length > 0 && <section className="import-files repository-downloads" aria-label="Downloads">
      <div className="list-toolbar"><h2>Downloads</h2></div>
      {actionError && <p className="field-error import-error" role="alert">{actionError}</p>}
      <div className="table-scroll"><table className="import-table"><thead><tr><th>Run</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{items.slice(visibleOffset, visibleOffset + downloadsPerPage).map(item => {
          const cancelling = item.cancel_requested && !['succeeded', 'cancelled'].includes(item.state)
          return <tr key={item.id}>
            <td><strong title={item.run_name}>{item.run_name}</strong><small>{item.accession} · {item.filename}</small></td>
            <td className="import-status">
              <span className={item.state === 'succeeded' ? 'batch-import-complete' : item.state === 'failed' ? 'batch-import-error' : undefined}>{cancelling ? 'Canceling' : stateLabels[item.state]}</span>
              {item.state === 'downloading' && !cancelling && <><progress aria-label={`Download progress for ${item.filename}`} max={item.byte_size || 1} value={item.bytes_received} /><small>{formatBytes(item.bytes_received)} of {formatBytes(item.byte_size)}</small></>}
              {item.state === 'succeeded' && Boolean(item.sdrf_rows) && <small>{item.sdrf_rows} sample {item.sdrf_rows === 1 ? 'row' : 'rows'} added</small>}
              {item.error && <small className="batch-import-error">{item.error}</small>}
            </td>
            <td className="import-row-action">
              {['failed', 'cancelled'].includes(item.state) && <button type="button" className="button button-secondary button-small" onClick={() => void action(item.id, 'retry')} aria-label={`Retry ${item.run_name}`} disabled={acting.includes(item.id)}>Retry</button>}
              {!['failed', 'cancelled', 'succeeded'].includes(item.state) && <button type="button" className="button button-secondary button-small" onClick={() => void action(item.id, 'cancel')} aria-label={`Cancel ${item.run_name}`} disabled={acting.includes(item.id) || item.cancel_requested}>Cancel</button>}
              {item.state === 'succeeded' && item.run_id && <Link className="button button-secondary button-small" to={`/projects/${item.project_id}/runs/${item.run_id}`} aria-label={`Open ${item.run_name}`}>Open</Link>}
            </td>
          </tr>
        })}</tbody></table></div>
      {items.length > downloadsPerPage && <Pager offset={visibleOffset} pageSize={downloadsPerPage} total={items.length} label="downloads" onChange={setDownloadOffset} />}
    </section>}
  </>
}
