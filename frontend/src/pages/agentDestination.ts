type Named = { id: string, name: string }
type ExperimentOption = Named & { projectId: string }

export function resolveProjectId(projectId: string, projects: Array<{ id: string }>) {
  return projects.some(project => project.id === projectId) ? projectId : projects[0]?.id || ''
}

/** The project and experiment that the form shows are always the ones it saves. */
export function resolveDestination(projectId: string, experimentId: string, projects: Named[], experiments: ExperimentOption[]) {
  const selectedProjectId = resolveProjectId(projectId, projects)
  const available = experiments.filter(experiment => experiment.projectId === selectedProjectId)
  const selected = available.find(experiment => experiment.id === experimentId) ?? available[0]
  return { projectId: selectedProjectId, experimentId: selected?.id ?? '', available }
}

export function destinationLabel(agent: { destinationMode: 'inbox' | 'direct', destinationExperimentId?: string }, experiments: ExperimentOption[], projects: Named[]) {
  if (agent.destinationMode === 'inbox') return 'Inbox'
  const experiment = experiments.find(item => item.id === agent.destinationExperimentId)
  if (!experiment) return undefined
  const project = projects.find(item => item.id === experiment.projectId)
  return project ? `${project.name} · ${experiment.name}` : experiment.name
}
