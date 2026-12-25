import { ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { projectRunsPath } from '../navigation'
import { PageHeader } from './Page'

export type ProjectSection = 'runs' | 'metadata' | 'external'

export function ProjectHeader({ projectId, name, active, actions }: { projectId: string, name?: string, active: ProjectSection, actions?: ReactNode }) {
  const base = `/projects/${encodeURIComponent(projectId)}`
  const title = name || 'Project'
  const tabs: Array<{ id: ProjectSection, label: string, to: string }> = [
    { id: 'runs', label: 'Runs', to: projectRunsPath(projectId) },
    { id: 'metadata', label: 'Metadata', to: `${base}/metadata` },
    { id: 'external', label: 'External files', to: `${base}/external` }
  ]
  return <>
    <nav className="breadcrumb" aria-label="Breadcrumb"><Link to="/projects">Projects</Link><ChevronRight size={13} aria-hidden="true" /><span>{title}</span></nav>
    <PageHeader title={title} actions={actions} />
    <nav className="section-tabs" aria-label="Project sections">
      {tabs.map(tab => <Link key={tab.id} to={tab.to} className={tab.id === active ? 'active' : ''} aria-current={tab.id === active ? 'page' : undefined}>{tab.label}</Link>)}
    </nav>
  </>
}
