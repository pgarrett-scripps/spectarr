import { ExternalLink, RotateCw, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { ApiErrorBanner, EmptyState, LoadingState, PageHeader } from '../components/Page'
import type { Dataset } from '../types'

export function Datasets() {
  const auth = useAuth()
  const canEdit = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const resource = useResource<Dataset[] | null>(api.datasets, null)
  const [working, setWorking] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const poll = useRef(resource.poll)
  poll.current = resource.poll
  const waiting = resource.data?.some(isWaiting) ?? false
  useEffect(() => {
    if (!waiting) return
    const timer = window.setInterval(() => poll.current(), 5000)
    return () => window.clearInterval(timer)
  }, [waiting])

  const act = async (dataset: Dataset, action: () => Promise<unknown>) => {
    setWorking(dataset.id)
    setError(null)
    try {
      await action()
      resource.refresh()
    } catch (reason) {
      setError(`${dataset.id}: ${reason instanceof Error ? reason.message : 'That did not work'}`)
    } finally {
      setWorking(null)
    }
  }

  return <>
    <PageHeader title="Datasets" />
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {error && <div className="message-banner" role="alert">{error}</div>}
    {!resource.data && !resource.error && <LoadingState label="Loading datasets" />}
    {resource.data?.length === 0 && <EmptyState title="No datasets yet" description="Select runs and set their dataset, such as PXD000001." />}
    {resource.data && resource.data.length > 0 && <section className="panel table-panel"><div className="table-scroll"><table className="datasets-table">
      <caption className="sr-only">Datasets</caption>
      <thead><tr><th scope="col">Dataset</th><th scope="col" className="numeric-cell">Runs</th><th scope="col" className="numeric-cell">Described</th><th scope="col" className="wide-only">SDRF file</th>{canEdit && <th scope="col" className="wide-only"><span className="sr-only">Actions</span></th>}</tr></thead>
      <tbody>{resource.data.map(dataset => <tr key={dataset.id}>
        <td className="run-cell"><Link className="row-link" to={`/runs?dataset=${encodeURIComponent(dataset.id)}`}>{dataset.id}</Link>{dataset.url && <a href={dataset.url} target="_blank" rel="noreferrer" aria-label={`${dataset.id} on PRIDE`}><ExternalLink size={14} /></a>}{dataset.title && <small>{dataset.title}</small>}</td>
        <td className="numeric-cell">{dataset.runs.toLocaleString()}</td>
        <td className="numeric-cell">{dataset.described_runs.toLocaleString()}</td>
        <td className="wide-only"><SdrfChoice dataset={dataset} disabled={!canEdit || working !== null} onChoose={sdrf => void act(dataset, () => api.chooseSdrf(dataset.id, sdrf))} />{dataset.error && <small className="field-error">{dataset.error}</small>}</td>
        {canEdit && <td className="import-row-action wide-only">
          {dataset.can_look_up && <button type="button" className="icon-button" title="Check PRIDE again" aria-label={`Check PRIDE again for ${dataset.id}`} disabled={working !== null || isWaiting(dataset)} onClick={() => void act(dataset, () => api.refreshDataset(dataset.id))}><RotateCw size={16} /></button>}
          <label className="icon-button" title="Upload SDRF"><Upload size={16} aria-hidden="true" /><input type="file" className="sr-only" accept=".tsv,.txt" aria-label={`Upload SDRF for ${dataset.id}`} disabled={working !== null} onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) void act(dataset, () => api.uploadSdrf(dataset.id, file))
          }} /></label>
        </td>}
      </tr>)}</tbody>
    </table></div></section>}
  </>
}

const isWaiting = (dataset: Dataset) => dataset.can_look_up && !dataset.checked_at

function SdrfChoice({ dataset, disabled, onChoose }: { dataset: Dataset, disabled: boolean, onChoose: (sdrf: string) => void }) {
  if (!dataset.sdrf_files.length) return <span className="muted-cell">{isWaiting(dataset) ? 'Checking PRIDE' : dataset.error ? '' : 'None'}</span>
  const best = dataset.sdrf_choice === 'auto' && dataset.sdrf_files.find(file => file.id === dataset.sdrf_file_id)
  return <select className="toolbar-select" aria-label={`SDRF file for ${dataset.id}`} value={dataset.sdrf_choice} disabled={disabled} onChange={event => onChoose(event.target.value)}>
    <option value="auto">Best match{best ? `: ${best.filename}` : ''}</option>
    {dataset.sdrf_files.map(file => <option key={file.id} value={file.id}>{file.filename} ({file.matched_runs} {file.matched_runs === 1 ? 'run' : 'runs'})</option>)}
    <option value="none">None</option>
  </select>
}
