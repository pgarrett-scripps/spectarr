import { describe, expect, it } from 'vitest'
import { destinationLabel, resolveDestination, resolveProjectId } from './agentDestination'

const projects = [{ id: 'project-a', name: 'Alpha' }, { id: 'project-b', name: 'Beta' }]
const experiments = [
  { id: 'a1', projectId: 'project-a', name: 'Pilot' },
  { id: 'b1', projectId: 'project-b', name: 'Main' },
  { id: 'b2', projectId: 'project-b', name: 'Repeat' }
]

describe('agent destination', () => {
  it('keeps a valid scientific project', () => {
    expect(resolveProjectId('project-b', projects)).toBe('project-b')
  })

  it('replaces a system inbox project with the first scientific project', () => {
    expect(resolveProjectId('system-inbox', projects)).toBe('project-a')
  })

  it('never pairs a project with an experiment from another one', () => {
    expect(resolveDestination('project-b', 'b2', projects, experiments)).toMatchObject({ projectId: 'project-b', experimentId: 'b2' })
    expect(resolveDestination('project-b', 'a1', projects, experiments)).toMatchObject({ projectId: 'project-b', experimentId: 'b1' })
    expect(resolveDestination('project-b', '', projects, [])).toMatchObject({ experimentId: '' })
  })

  it('names the destination, or nothing when its experiment is gone', () => {
    expect(destinationLabel({ destinationMode: 'inbox', destinationExperimentId: 'a1' }, experiments, projects)).toBe('Inbox')
    expect(destinationLabel({ destinationMode: 'direct', destinationExperimentId: 'b2' }, experiments, projects)).toBe('Beta · Repeat')
    expect(destinationLabel({ destinationMode: 'direct', destinationExperimentId: 'gone' }, experiments, projects)).toBeUndefined()
  })
})
