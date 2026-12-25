import { Check, Copy } from 'lucide-react'
import { useEffect, useState } from 'react'

export function CopyField({ label, value, disabled = false }: { label: string, value: string, disabled?: boolean }) {
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(false), 2000)
    return () => window.clearTimeout(timer)
  }, [copied])
  const copy = async () => {
    setError(false)
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
    } catch {
      setError(true)
    }
  }
  return <div className="copy-field">
    <span>{label}</span>
    <code>{value}</code>
    <button type="button" className="button button-secondary button-small" aria-label={`Copy ${label}`} disabled={disabled} onClick={() => void copy()}>{copied ? <Check size={14} /> : <Copy size={14} />}{copied ? 'Copied' : 'Copy'}</button>
    {error && <p role="alert">Could not copy. Select the text instead.</p>}
  </div>
}
