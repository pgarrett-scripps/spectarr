import { X } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'

export function Dialog({ title, busy = false, onClose, children }: { title: string, busy?: boolean, onClose: () => void, children: ReactNode }) {
  const titleId = useId()
  return <div className="modal-backdrop" role="presentation"><section className="modal-card" role="dialog" aria-modal="true" aria-labelledby={titleId}>
    <div className="modal-header"><div><h2 id={titleId}>{title}</h2></div><button type="button" className="icon-button" aria-label="Close" disabled={busy} onClick={onClose}><X size={18} /></button></div>
    {children}
  </section></div>
}

export function ConfirmDialog({ title, message, action, onConfirm, onClose }: {
  title: string
  message?: string
  action: string
  onConfirm: () => Promise<unknown>
  onClose: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const confirm = async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
      onClose()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'That did not work')
      setBusy(false)
    }
  }
  return <Dialog title={title} busy={busy} onClose={onClose}>
    <div className="modal-fields">
      {message && <p>{message}</p>}
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="modal-actions"><button type="button" className="button button-secondary" disabled={busy} onClick={onClose}>Cancel</button><button type="button" className="button button-danger" disabled={busy} onClick={() => void confirm()}>{action}</button></div>
    </div>
  </Dialog>
}
