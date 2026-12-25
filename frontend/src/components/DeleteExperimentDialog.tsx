import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import type { Experiment, ExperimentDeletionPreview } from '../types'
import { formatBytes } from './Data'
import { Dialog } from './Dialog'
import { ApiErrorBanner, LoadingState } from './Page'

export function DeleteExperimentDialog({ experiment, onClose, onDeleted }: { experiment: Experiment, onClose: () => void, onDeleted: () => void }) {
  const preview = useResource<ExperimentDeletionPreview | null>(() => api.experimentDeletionPreview(experiment.id), null, experiment.id)
  const [confirmation, setConfirmation] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const remove = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (deleting || !preview.data || confirmation !== experiment.name) return
    setDeleting(true)
    setError(null)
    try {
      await api.deleteExperiment(experiment.id, confirmation)
      onDeleted()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not delete the experiment')
      setDeleting(false)
    }
  }

  return <Dialog title={`Delete ${experiment.name}?`} busy={deleting} onClose={onClose}>
    <form onSubmit={event => void remove(event)}>
      <div className="modal-fields">
        {preview.loading && !preview.data && <LoadingState label="Counting files" />}
        {preview.error && <ApiErrorBanner message={preview.error} onRetry={preview.refresh} />}
        {preview.data && <p>This permanently deletes {preview.data.runCount.toLocaleString()} {preview.data.runCount === 1 ? 'run' : 'runs'}: {preview.data.sourceCount.toLocaleString()} original and {preview.data.derivedCount.toLocaleString()} converted files ({formatBytes(preview.data.logicalBytes)}).</p>}
        <label><span>Type <strong>{experiment.name}</strong> to confirm</span><input value={confirmation} onChange={event => setConfirmation(event.target.value)} autoComplete="off" autoFocus /></label>
      </div>
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="modal-actions"><button type="button" className="button button-secondary" disabled={deleting} onClick={onClose}>Cancel</button><button type="submit" className="button button-danger" disabled={deleting || !preview.data || confirmation !== experiment.name}>{deleting ? 'Deleting' : 'Delete experiment'}</button></div>
    </form>
  </Dialog>
}
