import { request } from './client'

export type RepositoryFile = {
  id: string
  filename: string
  byte_size: number
  category: string
  supported: boolean
  reason?: string
  previously_imported: boolean
  checksum: { algorithm: string, value: string } | null
}
export type RepositoryDataset = {
  accession: string
  title: string
  description: string
  doi?: string
  license?: string
  url: string
  files: RepositoryFile[]
  free_bytes: number
  max_file_bytes: number
  download_concurrency?: number
}
export type RemoteImport = {
  id: string
  project_id: string
  experiment_id: string
  accession: string
  file_id: string
  filename: string
  run_name: string
  state: 'queued' | 'downloading' | 'verifying' | 'registering' | 'succeeded' | 'failed' | 'cancelled'
  byte_size: number
  bytes_received: number
  cancel_requested: boolean
  error?: string
  run_id?: string
}
export type RemoteSelection = { file_id: string, run_name: string }

export type DownloadSettings = {
  concurrency: number
  default_concurrency: number
  overridden: boolean
  enabled: boolean
  restore_mode: boolean
}

export const remoteApi = {
  settings: () => request<DownloadSettings>('/settings/downloads'),
  saveSettings: (concurrency: number | null) => request<DownloadSettings>('/settings/downloads', { method: 'PUT', body: JSON.stringify({ concurrency }) }),
  lookup: (accession: string, projectId?: string) => request<RepositoryDataset>(`/repositories/pride?${new URLSearchParams({ accession, ...(projectId ? { project_id: projectId } : {}) })}`),
  enqueue: (accession: string, experimentId: string, files: RemoteSelection[], key: string) => request<RemoteImport[]>('/remote-imports', {
    method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify({ accession, experiment_id: experimentId, files })
  }),
  list: async (projectId?: string): Promise<RemoteImport[]> => {
    const results: RemoteImport[] = []
    while (true) {
      const page = await request<RemoteImport[]>(`/remote-imports?${new URLSearchParams({ limit: '500', offset: String(results.length), ...(projectId ? { project_id: projectId } : {}) })}`)
      results.push(...page)
      if (page.length < 500) return results
    }
  },
  action: (id: string, action: 'cancel' | 'retry') => request<RemoteImport>(`/remote-imports/${encodeURIComponent(id)}/${action}`, { method: 'POST' })
}
