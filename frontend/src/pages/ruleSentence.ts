import type { AutomationRule, ProcessingProfile } from '../types'

type Named = { id: string, name: string }

export function ruleSentence(rule: AutomationRule, presets: ProcessingProfile[], projects: Named[], instruments: Named[]) {
  return { source: sourceLabel(rule, projects, instruments), actions: actionLabels(rule, presets).join(', ') }
}

function sourceLabel(rule: AutomationRule, projects: Named[], instruments: Named[]) {
  if (rule.scope === 'project') return `New files in ${projects.find(item => item.id === rule.projectId)?.name ?? 'one project'}`
  if (rule.scope === 'instrument') return `New files from ${instruments.find(item => item.id === rule.instrumentId)?.name ?? 'one instrument'}`
  return 'All new files'
}

function actionLabels(rule: AutomationRule, presets: ProcessingProfile[]) {
  const actions: string[] = []
  if (rule.extractMetadata) actions.push('index spectra')
  if (rule.deepQc) actions.push('calculate quality metrics')
  for (const id of rule.profileIds) {
    const preset = presets.find(item => item.id === id)
    if (!preset) actions.push('convert files')
    else actions.push(preset.name === `Standard ${preset.outputFormat}` ? `convert to ${preset.outputFormat}` : `convert to ${preset.outputFormat} (${preset.name})`)
  }
  if (rule.generateMzml && rule.profileIds.length === 0) actions.push('convert to mzML')
  return actions
}
