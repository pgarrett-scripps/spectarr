import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import type { ConversionFormat, ProcessingProfile } from '../types'
import { Dialog } from './Dialog'
import { presetTargets } from './presetTargets'

type Parameters = ProcessingProfile['parameters']

export function PresetDialog({ preset, onClose, onSaved }: { preset?: ProcessingProfile, onClose: () => void, onSaved: () => void }) {
  const [format, setFormat] = useState<ConversionFormat>(preset?.outputFormat ?? 'mzML')
  const [target, setTarget] = useState<Parameters['preset']>(preset?.parameters.preset)
  const [centroid, setCentroid] = useState(preset?.parameters.filters.some(managedPeakFilter) ?? false)
  const [ms2Only, setMs2Only] = useState(preset?.parameters.filters.some(managedLevelFilter) ?? false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    const parameters: Parameters = target ? {
      preset: target,
      filters: [],
      mzPrecision: 64,
      intensityPrecision: 32,
      compression: 'none',
      indexed: true
    } : {
      preset: undefined,
      filters: [
        ...(preset?.parameters.filters.filter(filter => !managedPeakFilter(filter) && !managedLevelFilter(filter)) ?? []),
        ...(centroid ? [{ kind: 'peak_picking', algorithm: 'vendor', ms_levels: [1, 2] }] : []),
        ...(ms2Only ? [{ kind: 'ms_level', levels: [2] }] : [])
      ],
      mzPrecision: Number(form.get('mzPrecision')) as 32 | 64,
      intensityPrecision: Number(form.get('intensityPrecision')) as 32 | 64,
      compression: String(form.get('compression')) as Parameters['compression'],
      indexed: form.get('indexed') === 'on'
    }
    const values = { name: preset?.system ? preset.name : String(form.get('name')), description: String(form.get('description')), outputFormat: format, parameters }
    setSubmitting(true)
    setError(null)
    try {
      if (preset) await api.updateProcessingProfile(preset.id, values)
      else await api.createProcessingProfile(values)
      onSaved()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save the preset')
      setSubmitting(false)
    }
  }

  return <Dialog title={preset ? `Edit ${preset.name}` : 'New preset'} busy={submitting} onClose={onClose}>
    <form onSubmit={event => void save(event)}><fieldset className="modal-fields form-fields" disabled={submitting}>
      {!preset?.system && <label><span>Name</span><input name="name" required defaultValue={preset?.name} /></label>}
      <label><span>Description</span><input name="description" defaultValue={preset?.description} /></label>
      <label><span>Made for</span><select value={target ?? ''} onChange={event => {
        const value = event.target.value as NonNullable<Parameters['preset']> | ''
        setTarget(value || undefined)
        if (value) setFormat(value === 'casanovo_mgf' ? 'MGF' : 'mzML')
      }}><option value="">Custom</option>{Object.entries(presetTargets).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      {!target && <>
        <label><span>Output format</span><select value={format} onChange={event => setFormat(event.target.value as ConversionFormat)}><option value="mzML">mzML</option><option value="MGF">MGF</option><option value="MS2">MS2</option><option value="mzXML">mzXML</option></select></label>
        <div className="field-grid">
          <label><span>m/z precision</span><select name="mzPrecision" defaultValue={preset?.parameters.mzPrecision ?? 64}><option value="64">64 bit</option><option value="32">32 bit</option></select></label>
          <label><span>Intensity precision</span><select name="intensityPrecision" defaultValue={preset?.parameters.intensityPrecision ?? 32}><option value="32">32 bit</option><option value="64">64 bit</option></select></label>
        </div>
        <label><span>Compression</span><select name="compression" defaultValue={preset?.parameters.compression ?? 'zlib'}><option value="zlib">zlib</option><option value="numpress">Numpress</option><option value="none">None</option></select></label>
        <label className="check-field"><input type="checkbox" name="indexed" defaultChecked={preset?.parameters.indexed ?? true} /><span>Include index</span></label>
        <label className="check-field"><input type="checkbox" checked={centroid} onChange={event => setCentroid(event.target.checked)} /><span>Centroid peaks</span></label>
        <label className="check-field"><input type="checkbox" checked={ms2Only} onChange={event => setMs2Only(event.target.checked)} /><span>MS2 spectra only</span></label>
      </>}
    </fieldset>
    {error && <div className="modal-error" role="alert">{error}</div>}
    <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting}>Save preset</button></div></form>
  </Dialog>
}

function managedPeakFilter(filter: Record<string, unknown>) {
  return filter.kind === 'peak_picking' && filter.algorithm === 'vendor' && JSON.stringify(filter.ms_levels) === '[1,2]'
}

function managedLevelFilter(filter: Record<string, unknown>) {
  return filter.kind === 'ms_level' && JSON.stringify(filter.levels) === '[2]'
}
