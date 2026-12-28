import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import type { Run } from '../types'
import { Dialog } from './Dialog'

const mainNames = ['organism', 'tissue', 'disease', 'condition', 'donor', 'sample']
const otherNames = ['cell type', 'cell line', 'label', 'enzyme', 'fraction', 'instrument', 'method', 'date']
const DATASET = 'dataset'
const capitalized = (name: string) => name.charAt(0).toUpperCase() + name.slice(1)

/** The value all runs share, or undefined when they differ. */
function shared(runs: Run[], read: (run: Run) => string | undefined): string | undefined {
  const first = read(runs[0]) ?? ''
  return runs.every(run => (read(run) ?? '') === first) ? first : undefined
}

export function RunValuesDialog({ runs, onClose, onSaved }: { runs: Run[], onClose: () => void, onSaved: () => void }) {
  const [changes, setChanges] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const known = new Set([...mainNames, ...otherNames])
  const more = [...otherNames, ...new Set(runs.flatMap(run => Object.keys(run.given)).filter(name => !known.has(name)))]

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (saving) return
    setSaving(true)
    setError(null)
    const { [DATASET]: dataset, ...values } = changes
    try {
      await api.setRunValues(runs.map(run => run.id), values, dataset)
      onSaved()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save the values')
      setSaving(false)
    }
  }

  const field = (name: string) => {
    const set = shared(runs, run => name === DATASET ? run.dataset : run.given[name])
    const current = name === DATASET ? set : shared(runs, run => run.about[name])
    return <label key={name}>
      <span>{capitalized(name)}</span>
      <input name={name} maxLength={name === DATASET ? 100 : 1000} value={changes[name] ?? set ?? ''} placeholder={set === undefined || current === undefined ? 'Different values' : current} onChange={event => {
        const value = event.target.value
        setChanges(current => {
          const next = { ...current, [name]: value }
          if (value === set) delete next[name]
          return next
        })
      }} />
    </label>
  }

  return <Dialog title={runs.length === 1 ? 'Set values' : `Set values of ${runs.length} runs`} busy={saving} onClose={onClose}>
    <form onSubmit={event => void save(event)}>
      <fieldset className="modal-fields form-fields run-values-form" disabled={saving}>
        {[DATASET, ...mainNames].map(field)}
        <details><summary>More</summary><div className="run-values-form">{more.map(field)}</div></details>
      </fieldset>
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="modal-actions"><button type="button" className="button button-secondary" disabled={saving} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={saving || !Object.keys(changes).length}>{saving ? 'Saving' : 'Save'}</button></div>
    </form>
  </Dialog>
}
