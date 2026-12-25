import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import type { ProcessingBatch, ProcessingBatchPreview } from '../types'
import { Dialog } from './Dialog'
import { ApiErrorBanner, LoadingState } from './Page'

export interface ConvertScope {
  scopeType: 'project' | 'experiments' | 'runs'
  scopeIds: string[]
  label: string
}

export function ConvertDialog({ scope, onClose, onQueued }: { scope: ConvertScope, onClose: () => void, onQueued?: () => void }) {
  const presets = useResource(api.processingProfiles, [])
  const enabled = presets.data.filter(preset => preset.enabled)
  const [chosen, setChosen] = useState<string[] | null>(null)
  const [mode, setMode] = useState<ProcessingBatch['mode']>('missing')
  const [preview, setPreview] = useState<ProcessingBatchPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [queued, setQueued] = useState<number | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const standard = enabled.find(preset => preset.name === 'Standard mzML') ?? enabled[0]
  const recipeIds = chosen ?? (standard ? [standard.id] : [])
  const request = { scopeType: scope.scopeType, scopeIds: scope.scopeIds, recipeIds, mode }
  const requestKey = JSON.stringify(request)
  const latest = useRef(request)
  latest.current = request

  useEffect(() => {
    setError(null)
    if (latest.current.recipeIds.length === 0) {
      setPreview(null)
      setPreviewing(false)
      return
    }
    let current = true
    setPreviewing(true)
    api.previewProcessingBatch(latest.current)
      .then(value => { if (current) setPreview(value) })
      .catch(reason => {
        if (!current) return
        setPreview(null)
        setError(reason instanceof Error ? reason.message : 'Could not check these files')
      })
      .finally(() => { if (current) setPreviewing(false) })
    return () => { current = false }
  }, [requestKey])

  const count = preview?.queueCount ?? 0
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting || previewing || count === 0) return
    setSubmitting(true)
    setError(null)
    try {
      const batch = await api.createProcessingBatch(request)
      setQueued(batch.queuedCount)
      onQueued?.()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not start the conversion')
    } finally {
      setSubmitting(false)
    }
  }

  return <Dialog title="Convert files" busy={submitting} onClose={onClose}>
    {queued !== null ? <div className="modal-fields">
      <p role="status">{queued.toLocaleString()} {queued === 1 ? 'conversion' : 'conversions'} queued.</p>
      <div className="modal-actions"><Link className="button button-secondary" to="/jobs?show=active">View jobs</Link><button className="button button-primary" onClick={onClose}>Done</button></div>
    </div> : <form onSubmit={event => void submit(event)}>
      <fieldset className="modal-fields form-fields" disabled={submitting}>
        <p>{scope.label}</p>
        {presets.error && <ApiErrorBanner message={presets.error} onRetry={presets.refresh} />}
        {presets.loading && presets.data.length === 0 ? <LoadingState label="Loading formats" /> : <fieldset className="choice-fieldset"><legend>Convert to</legend>{enabled.map(preset => <label className="check-field" key={preset.id} title={preset.description}><input type="checkbox" checked={recipeIds.includes(preset.id)} onChange={() => setChosen(recipeIds.includes(preset.id) ? recipeIds.filter(id => id !== preset.id) : [...recipeIds, preset.id])} /><span>{preset.name}</span>{!preset.name.includes(preset.outputFormat) && <span className="format-chip">{preset.outputFormat}</span>}</label>)}</fieldset>}
        <label><span>Already converted files</span><select value={mode} onChange={event => setMode(event.target.value as ProcessingBatch['mode'])}><option value="missing">Skip</option><option value="missing_or_stale">Convert again if outdated</option><option value="force">Convert again</option></select></label>
        <p className="convert-preview" role="status">{recipeIds.length === 0 ? 'Choose a format' : preview ? previewText(preview) : previewing ? 'Checking files' : ''}</p>
      </fieldset>
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting || previewing || count === 0}>{submitting ? 'Starting' : count > 0 ? `Convert ${count.toLocaleString()} ${count === 1 ? 'file' : 'files'}` : 'Convert'}</button></div>
    </form>}
  </Dialog>
}

function previewText(preview: ProcessingBatchPreview): string {
  const parts = [
    [preview.queueCount, 'to convert'],
    [preview.currentCount, 'already converted'],
    [preview.queuedCount, 'already in progress'],
    [preview.staleCount, 'outdated'],
    [preview.incompatibleCount, 'cannot be converted']
  ] as const
  return parts.filter(([value], index) => index === 0 || value > 0).map(([value, label]) => `${value.toLocaleString()} ${label}`).join(' · ')
}
