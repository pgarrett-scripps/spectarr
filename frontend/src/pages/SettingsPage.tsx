import { Link, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { AccountSettings } from '../components/AccountSettings'
import { ApiAccessSettings } from '../components/ApiAccessSettings'
import { BackupSettings } from '../components/BackupSettings'
import { DownloadSettings } from '../components/DownloadSettings'
import { PageHeader } from '../components/Page'
import { UsersSettings } from '../components/UsersSettings'

const tabs = [
  { id: 'account', label: 'Account', adminOnly: false, content: AccountSettings },
  { id: 'api', label: 'API access', adminOnly: false, content: ApiAccessSettings },
  { id: 'users', label: 'Users', adminOnly: true, content: UsersSettings },
  { id: 'backups', label: 'Backups', adminOnly: true, content: BackupSettings },
  { id: 'downloads', label: 'Downloads', adminOnly: true, content: DownloadSettings }
]

export function SettingsPage() {
  const [searchParams] = useSearchParams()
  const isAdmin = useAuth().user?.role === 'admin'
  const requested = searchParams.get('tab') ?? searchParams.get('section')
  const visible = tabs.filter(tab => isAdmin || !tab.adminOnly)
  const selected = visible.find(tab => tab.id === requested) ?? visible[0]
  const Content = selected.content
  return <>
    <PageHeader title="Settings" />
    <nav className="section-tabs" aria-label="Settings">{visible.map(tab => <Link key={tab.id} to={`/settings?tab=${tab.id}`} className={tab === selected ? 'active' : ''} aria-current={tab === selected ? 'page' : undefined}>{tab.label}</Link>)}</nav>
    <Content />
  </>
}
