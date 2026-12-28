import { Download } from 'lucide-react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import type { SdrfExport } from '../types'
import { Dialog } from './Dialog'
import { saveBlob } from './saveBlob'

const count = (value: number, word: string) => `${value.toLocaleString()} ${word}${value === 1 ? '' : 's'}`

export function SdrfDialog({ loadRunIds, filename, onClose }: { loadRunIds: () => Promise<string[]>, filename: string, onClose: () => void }) {
  const resource = useResource<SdrfExport | null>(async () => api.exportSdrf(await loadRunIds()), null)
  const table = resource.data
  const errors = table?.messages.filter(item => item.severity === 'error') ?? []
  return <Dialog title="Download SDRF" onClose={onClose}>
    <div className="modal-fields">
      {resource.error && <div className="modal-error" role="alert">{resource.error} <button type="button" className="button button-secondary button-small" onClick={resource.refresh}>Retry</button></div>}
      {!table && !resource.error && <p role="status">Checking the table</p>}
      {table && <>
        <p role="status">{count(table.runs, 'run')}, {count(table.rows, 'row')}. {table.valid ? 'Valid SDRF 2.0.0.' : 'Not valid yet.'}</p>
        {table.missing.length > 0 && <table className="sdrf-missing"><thead><tr><th scope="col">Missing</th><th scope="col" className="numeric-cell">Rows</th></tr></thead>
          <tbody>{table.missing.map(item => <tr key={item.column}><td>{item.name}</td><td className="numeric-cell">{item.rows.toLocaleString()}</td></tr>)}</tbody></table>}
        {errors.length > 0 && <ul className="sdrf-errors">{errors.slice(0, 20).map(item => <li key={item.message}>{item.message}</li>)}</ul>}
      </>}
    </div>
    <div className="modal-actions"><button type="button" className="button button-secondary" onClick={onClose}>Close</button><button type="button" className="button button-primary" disabled={!table} onClick={() => {
      if (table) saveBlob(new Blob([table.content], { type: 'text/tab-separated-values' }), filename)
    }}><Download size={16} /> Download</button></div>
  </Dialog>
}
