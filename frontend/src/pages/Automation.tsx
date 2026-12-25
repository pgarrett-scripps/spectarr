import { Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { Dialog } from '../components/Dialog'
import { ApiErrorBanner, LoadingState, PageHeader, Panel } from '../components/Page'
import { PresetDialog } from '../components/PresetDialog'
import { presetTargets } from '../components/presetTargets'
import { Switch } from '../components/Switch'
import type { AutomationRule, Instrument, ProcessingProfile, Project } from '../types'
import { ruleSentence } from './ruleSentence'

export function Automation() {
  const rules = useResource<AutomationRule[]>(api.automationRules, [])
  const presets = useResource<ProcessingProfile[]>(api.processingProfiles, [])
  const projects = useResource<Project[]>(api.projects, [])
  const instruments = useResource<Instrument[]>(api.instruments, [])
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<ProcessingProfile | 'new' | null>(null)
  const [updating, setUpdating] = useState(false)
  const [ruleError, setRuleError] = useState<string | null>(null)
  const [presetError, setPresetError] = useState<string | null>(null)

  const update = async (action: () => Promise<unknown>, refresh: () => void, report: (message: string | null) => void) => {
    setUpdating(true)
    report(null)
    try {
      await action()
      refresh()
    } catch (reason) {
      report(reason instanceof Error ? reason.message : 'Could not save the change')
    } finally {
      setUpdating(false)
    }
  }

  return <>
    <PageHeader title="Automation" />
    {rules.error && <ApiErrorBanner message={`Rules: ${rules.error}`} onRetry={rules.refresh} />}
    {presets.error && <ApiErrorBanner message={`Presets: ${presets.error}`} onRetry={presets.refresh} />}
    <Panel className="table-panel" title="Rules" actions={<button className="button button-primary button-small" disabled={presets.loading || Boolean(presets.error)} onClick={() => setCreating(true)}><Plus size={14} /> New rule</button>}>
      {ruleError && <div className="modal-error" role="alert">{ruleError}</div>}
      {rules.loading && rules.data.length === 0 && <LoadingState label="Loading rules" />}
      {!rules.loading && !rules.error && rules.data.length === 0 && <p className="settings-empty">No rules</p>}
      <ul className="switch-list">{rules.data.map(rule => {
        const sentence = ruleSentence(rule, presets.data, projects.data, instruments.data)
        return <li key={rule.id} className={rule.enabled ? '' : 'switched-off'}>
          <div><p>{sentence.source} <span aria-label="then">→</span> {sentence.actions}</p><small>{rule.name}</small></div>
          <Switch label={rule.name} checked={rule.enabled} disabled={updating} onChange={enabled => void update(() => api.updateAutomationRule(rule.id, { enabled }), rules.refresh, setRuleError)} />
        </li>
      })}</ul>
    </Panel>
    <Panel className="table-panel" title="Conversion presets" actions={<button className="button button-secondary button-small" onClick={() => setEditing('new')}><Plus size={14} /> New preset</button>}>
      {presetError && <div className="modal-error" role="alert">{presetError}</div>}
      {presets.loading && presets.data.length === 0 && <LoadingState label="Loading presets" />}
      <ul className="switch-list">{presets.data.map(preset => {
        const target = preset.parameters.preset && presetTargets[preset.parameters.preset]
        const details = [preset.outputFormat, target && `Made for ${target.replace(/ \(.*/, '')}`, !preset.system && preset.description].filter(Boolean).join(' · ')
        return <li key={preset.id} className={preset.enabled ? '' : 'switched-off'}>
          <div><p>{preset.name}</p><small>{details}</small></div>
          <button className="button button-ghost button-small" aria-label={`Edit ${preset.name}`} onClick={() => setEditing(preset)}>Edit</button>
          <Switch label={preset.name} checked={preset.enabled} disabled={updating} onChange={enabled => void update(() => api.updateProcessingProfile(preset.id, { enabled }), presets.refresh, setPresetError)} />
        </li>
      })}</ul>
    </Panel>
    {creating && <NewRuleDialog presets={presets.data.filter(preset => preset.enabled)} projects={projects.data.filter(project => !project.systemKey)} instruments={instruments.data} onClose={() => setCreating(false)} onCreated={() => {
      setCreating(false)
      rules.refresh()
    }} />}
    {editing && <PresetDialog preset={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} onSaved={() => {
      setEditing(null)
      presets.refresh()
    }} />}
  </>
}

function NewRuleDialog({ presets, projects, instruments, onClose, onCreated }: {
  presets: ProcessingProfile[]
  projects: Project[]
  instruments: Instrument[]
  onClose: () => void
  onCreated: () => void
}) {
  const [scope, setScope] = useState<AutomationRule['scope']>('global')
  const [indexSpectra, setIndexSpectra] = useState(true)
  const [selected, setSelected] = useState<string[]>(() => presets.filter(preset => preset.name === 'Standard mzML').map(preset => preset.id))
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    if (!indexSpectra && selected.length === 0) {
      setError('Choose at least one thing to do')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      await api.createAutomationRule({
        name: String(form.get('name')),
        enabled: true,
        scope,
        projectId: scope === 'project' ? String(form.get('projectId')) : undefined,
        instrumentId: scope === 'instrument' ? String(form.get('instrumentId')) : undefined,
        extractMetadata: indexSpectra,
        profileIds: selected,
        deepQc: indexSpectra && form.get('deepQc') === 'on'
      })
      onCreated()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not create the rule')
      setSubmitting(false)
    }
  }

  return <Dialog title="New rule" busy={submitting} onClose={onClose}>
    <form onSubmit={event => void create(event)}><fieldset className="modal-fields form-fields" disabled={submitting}>
      <label><span>Name</span><input name="name" required autoFocus /></label>
      <label><span>Applies to</span><select name="scope" value={scope} onChange={event => setScope(event.target.value as AutomationRule['scope'])}><option value="global">All files</option><option value="project" disabled={projects.length === 0}>One project</option><option value="instrument" disabled={instruments.length === 0}>One instrument</option></select></label>
      {scope === 'project' && <label><span>Project</span><select name="projectId" required>{projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>}
      {scope === 'instrument' && <label><span>Instrument</span><select name="instrumentId" required>{instruments.map(instrument => <option key={instrument.id} value={instrument.id}>{instrument.name}</option>)}</select></label>}
      <fieldset className="choice-fieldset"><legend>Read</legend>
        <label className="check-field"><input type="checkbox" checked={indexSpectra} onChange={event => setIndexSpectra(event.target.checked)} /><span>Index spectra</span></label>
        {indexSpectra && <label className="check-field"><input type="checkbox" name="deepQc" defaultChecked /><span>Quality metrics</span></label>}
      </fieldset>
      {presets.length > 0 && <fieldset className="choice-fieldset"><legend>Convert to</legend>{presets.map(preset => <label className="check-field" key={preset.id}><input type="checkbox" checked={selected.includes(preset.id)} onChange={() => setSelected(current => current.includes(preset.id) ? current.filter(id => id !== preset.id) : [...current, preset.id])} /><span>{preset.name}{!preset.name.includes(preset.outputFormat) && ` (${preset.outputFormat})`}</span></label>)}</fieldset>}
    </fieldset>
    {error && <div className="modal-error" role="alert">{error}</div>}
    <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting}>Create and run on existing files</button></div></form>
  </Dialog>
}
