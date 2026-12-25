import { Check, Copy } from 'lucide-react'
import { useState } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import type { ArtifactAccess } from '../types'
import { ApiErrorBanner, LoadingState } from './Page'

const problems: Partial<Record<ArtifactAccess['availability'], string>> = {
  unmaterialized: 'The library copy is missing. You can still download the file.',
  missing: 'This file is missing from storage.',
  purged: 'This file was deleted to free space.',
  not_ready: 'This file is not ready yet.'
}

export function ArtifactLocation({ artifactId }: { artifactId: string }) {
  const resource = useResource<ArtifactAccess | null>(() => api.artifactAccess(artifactId), null, artifactId)
  const access = resource.data
  const problem = access && problems[access.availability]
  return <div className="artifact-location">
    {resource.loading && !access && <LoadingState label="Finding file" />}
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {problem && <p className="artifact-problem">{problem}</p>}
    {access && <dl>
      {access.server_path && <CopyRow label={access.is_directory ? 'Server folder' : 'Server path'} value={access.server_path} />}
      <CopyRow label="SHA-256" value={access.sha256} />
    </dl>}
  </div>
}

function CopyRow({ label, value }: { label: string, value: string }) {
  const [result, setResult] = useState<'copied' | 'failed' | null>(null)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value)
      setResult('copied')
    } catch {
      setResult('failed')
    }
  }
  return <div><dt>{label}</dt><dd><code>{value}</code><button className="icon-button" aria-label={`Copy ${label}`} onClick={() => void copy()}>{result === 'copied' ? <Check size={15} /> : <Copy size={15} />}</button>{result && <span role="status">{result === 'copied' ? 'Copied' : 'Select the text to copy it'}</span>}</dd></div>
}
