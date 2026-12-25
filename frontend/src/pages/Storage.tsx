import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import { formatBytes } from '../components/Data'
import { Dialog } from '../components/Dialog'
import { ApiErrorBanner, LoadingState, PageHeader } from '../components/Page'
import { projectRunsPath } from '../navigation'
import type { ConversionFormat, StorageLocation, StorageProject, StorageReclaimPreview } from '../types'

export function Storage() {
  const resource = useResource<StorageLocation[]>(api.storage, [])
  const auth = useAuth()
  const canDelete = auth.user?.role === 'admin' || auth.user?.role === 'operator'
  const [cleaning, setCleaning] = useState<StorageProject | null>(null)
  return <>
    <PageHeader title="Storage" />
    {resource.error && <ApiErrorBanner message={resource.error} onRetry={resource.refresh} />}
    {resource.loading && resource.data.length === 0 && <LoadingState label="Loading storage" />}
    {resource.data.map(location => <section key={location.id}>
      <DriveUsage location={location} />
      {location.projects.length > 0 && <section className="panel table-panel"><div className="table-scroll" role="region" aria-label="Size by project" tabIndex={0}><table className="storage-table">
        <caption className="sr-only">Size by project</caption>
        <thead><tr><th scope="col">Project</th><th scope="col" className="numeric-cell">Files</th><th scope="col" className="numeric-cell">Original</th><th scope="col" className="numeric-cell">Converted</th>{canDelete && <th scope="col"><span className="sr-only">Actions</span></th>}</tr></thead>
        <tbody>{location.projects.map(project => <tr key={project.projectId ?? 'none'}>
          <td>{project.projectId ? <Link className="row-link" to={projectRunsPath(project.projectId)}>{project.name}</Link> : project.name}</td>
          <td className="numeric-cell">{project.fileCount.toLocaleString()}</td>
          <td className="numeric-cell">{formatBytes(project.originalBytes)}</td>
          <td className="numeric-cell">{formatBytes(project.generatedBytes)}</td>
          {canDelete && <td className="row-action">{project.projectId && project.generatedBytes > 0 && <button className="button button-ghost button-small" aria-label={`Delete converted files in ${project.name}`} onClick={() => setCleaning(project)}>Delete converted</button>}</td>}
        </tr>)}</tbody>
      </table></div></section>}
    </section>)}
    {cleaning?.projectId && <DeleteConvertedDialog projectId={cleaning.projectId} name={cleaning.name} onClose={() => setCleaning(null)} onDeleted={resource.refresh} />}
  </>
}

function DriveUsage({ location }: { location: StorageLocation }) {
  const { usedBytes, capacityBytes, freeBytes } = location
  const otherBytes = Math.max(0, capacityBytes - freeBytes - usedBytes)
  const share = (value: number) => `${capacityBytes ? Math.min(100, value / capacityBytes * 100) : 0}%`
  return <section className="panel drive-usage" aria-label="Drive usage">
    <p><strong>{formatBytes(freeBytes)} free</strong> of {formatBytes(capacityBytes)}</p>
    <div className="drive-bar" aria-hidden="true">
      <i className="drive-spectarr" style={{ width: share(usedBytes) }} />
      <i className="drive-other" style={{ width: share(otherBytes) }} />
    </div>
    <dl>
      <div><dt><i className="drive-spectarr" />Spectarr</dt><dd>{formatBytes(usedBytes)}</dd></div>
      <div><dt><i className="drive-other" />Everything else on this drive</dt><dd>{formatBytes(otherBytes)}</dd></div>
      <div><dt><i className="drive-free" />Free</dt><dd>{formatBytes(freeBytes)}</dd></div>
    </dl>
    <code>{location.path}</code>
  </section>
}

const convertedFormats: ConversionFormat[] = ['mzML', 'MGF', 'MS2', 'mzXML']

function DeleteConvertedDialog({ projectId, name, onClose, onDeleted }: { projectId: string, name: string, onClose: () => void, onDeleted: () => void }) {
  const [formats, setFormats] = useState<ConversionFormat[]>(convertedFormats)
  const [preview, setPreview] = useState<StorageReclaimPreview | null>(null)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const available = useResource<StorageReclaimPreview | null>(() => api.previewStorageReclaim({ projectId, formats: convertedFormats }), null, projectId)

  useEffect(() => {
    let current = true
    setPreview(null)
    setError(null)
    if (!available.data || formats.length === 0) return
    if (formats.length === convertedFormats.length) {
      setPreview(available.data)
      return
    }
    api.previewStorageReclaim({ projectId, formats })
      .then(value => { if (current) setPreview(value) })
      .catch(reason => { if (current) setError(reason instanceof Error ? reason.message : 'Could not measure these files') })
    return () => { current = false }
  }, [projectId, formats, available.data])

  const formatCount = (format: ConversionFormat) => Object.entries(available.data?.formatCounts ?? {})
    .find(([key]) => key.toLowerCase() === format.toLowerCase())?.[1] ?? 0
  const present = convertedFormats.filter(format => formatCount(format) > 0)

  const remove = async () => {
    if (working || !preview?.artifactCount) return
    setWorking(true)
    setError(null)
    try {
      await api.reclaimStorage({ projectId, formats })
      onDeleted()
      onClose()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not delete the files')
      setWorking(false)
    }
  }

  return <Dialog title="Delete converted files" busy={working} onClose={onClose}>
    <div className="modal-fields">
      <p>{name}. Originals are kept.</p>
      {available.error && <ApiErrorBanner message={available.error} onRetry={available.refresh} />}
      {available.data && present.length > 0 && <fieldset className="choice-fieldset"><legend>Formats</legend>{present.map(format => <label className="check-field" key={format}><input type="checkbox" disabled={working} checked={formats.includes(format)} onChange={() => setFormats(current => current.includes(format) ? current.filter(item => item !== format) : [...current, format])} /><span>{format} ({formatCount(format).toLocaleString()})</span></label>)}</fieldset>}
      {available.data && present.length === 0 && <p>There are no converted files to delete.</p>}
      {preview !== null && preview.blockedCount > 0 && <p>{preview.blockedCount.toLocaleString()} {preview.blockedCount === 1 ? 'file is' : 'files are'} in use and will be kept.</p>}
      {error && <div className="modal-error" role="alert">{error}</div>}
      <div className="modal-actions"><button className="button button-secondary" disabled={working} onClick={onClose}>Cancel</button><button className="button button-danger" disabled={working || !preview?.artifactCount} onClick={() => void remove()}>{working ? 'Deleting' : preview?.artifactCount ? `Delete ${preview.artifactCount.toLocaleString()} ${preview.artifactCount === 1 ? 'file' : 'files'} (${formatBytes(preview.reclaimableBytes)})` : 'Delete'}</button></div>
    </div>
  </Dialog>
}
