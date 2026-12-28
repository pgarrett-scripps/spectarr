import { FlaskConical } from 'lucide-react'
import type { ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './auth/AuthContext'
import { Layout } from './components/Layout'
import { Agents } from './pages/Agents'
import { Automation } from './pages/Automation'
import { Datasets } from './pages/Datasets'
import { ImportRun } from './pages/ImportRun'
import { Jobs } from './pages/Jobs'
import { ExternalFiles } from './pages/ExternalFiles'
import { Projects } from './pages/Library'
import { Login } from './pages/Login'
import { NotFound } from './pages/NotFound'
import { Overview } from './pages/Overview'
import { ProjectDetails } from './pages/ProjectDetails'
import { RunDetail } from './pages/RunDetail'
import { Runs } from './pages/Runs'
import { SettingsPage } from './pages/SettingsPage'
import { Storage } from './pages/Storage'

export default function App() {
  const auth = useAuth()
  if (auth.loading) return <div className="app-loading"><span className="brand-mark"><FlaskConical size={18} /></span>Loading Spectarr</div>
  if (!auth.user) return <Login />
  return <Layout><Routes>
    <Route path="/" element={<Overview />} />
    <Route path="/projects" element={<Projects />} />
    <Route path="/projects/:projectId/runs" element={<Runs />} />
    <Route path="/projects/:projectId/runs/:runId/:tab?" element={<RunDetail />} />
    <Route path="/library" element={<Navigate to="/projects" replace />} />
    <Route path="/runs" element={<Runs />} />
    <Route path="/inbox" element={<Runs inbox />} />
    <Route path="/runs/import" element={auth.user.role === 'admin' || auth.user.role === 'operator' ? <ImportRun /> : <Navigate to="/projects" replace />} />
    <Route path="/runs/:runId/:tab?" element={<RunDetail />} />
    <Route path="/projects/:projectId/external" element={<ExternalFiles />} />
    <Route path="/projects/:projectId/details" element={<ProjectDetails />} />
    <Route path="/datasets" element={<Datasets />} />
    <Route path="/jobs" element={<Jobs />} />
    <Route path="/activity" element={<Navigate to="/jobs" replace />} />
    <Route path="/processing" element={<Navigate to="/jobs" replace />} />
    <Route path="/instruments" element={<AdminPage><Agents /></AdminPage>} />
    <Route path="/agents" element={<Navigate to="/instruments" replace />} />
    <Route path="/automation" element={<AdminPage><Automation /></AdminPage>} />
    <Route path="/storage" element={<Storage />} />
    <Route path="/integrations" element={<Navigate to="/settings?tab=api" replace />} />
    <Route path="/settings" element={<SettingsPage />} />
    <Route path="*" element={<NotFound />} />
  </Routes></Layout>
}

function AdminPage({ children }: { children: ReactNode }) {
  const auth = useAuth()
  return auth.user?.role === 'admin' ? children : <Navigate to="/" replace />
}
