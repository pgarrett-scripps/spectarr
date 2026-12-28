import { Columns3, ExternalLink, PaintBucket, Plus, Search, Trash2 } from 'lucide-react'
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import type { SdrfDocument, SdrfValidationReport } from '../types'
import { ConfirmDialog, Dialog } from './Dialog'
import { Pager } from './Pager'
import { sdrfLabel } from './sdrfLabel'

const PAGE_SIZE = 25
const groups = ['Sample', 'Acquisition', 'Factors', 'Other']
// Spectarr fills these in from the files of a run.
const isFixed = (column: string) => ['comment[data file]', 'comment[associated data file]'].includes(column.trim().toLowerCase())

export interface SdrfCell {
  row: number
  column?: number
}

interface Props {
  document: SdrfDocument
  validation?: SdrfValidationReport
  readOnly?: boolean
  disabled: boolean
  focus?: SdrfCell
  editCell: (row: number, column: number, value: string) => void
  editColumn: (column: number, value: string) => void
  addColumn: (name: string) => void
  removeColumn: (column: number) => void
  fillColumn: (column: number, value: string, rows: number[]) => void
  addSample: (row: number) => void
  removeRow: (row: number) => void
}

function fieldGroup(column: string) {
  const name = column.trim().toLowerCase()
  if (name === 'source name' || name.startsWith('characteristics[')) return 'Sample'
  if (name.startsWith('factor value[')) return 'Factors'
  return name === 'assay name' || name === 'technology type' || name.startsWith('comment[') ? 'Acquisition' : 'Other'
}

export function SdrfEditor({ document, validation, readOnly = false, disabled, focus, editCell, editColumn, addColumn, removeColumn, fillColumn, addSample, removeRow }: Props) {
  const [query, setQuery] = useState('')
  const [matches, setMatches] = useState<number[] | null>(null)
  const [group, setGroup] = useState('All')
  const [offset, setOffset] = useState(0)
  const [target, setTarget] = useState<SdrfCell>()
  const [removing, setRemoving] = useState<number | null>(null)
  const [managing, setManaging] = useState(false)
  const [filling, setFilling] = useState(false)
  const runRows = new Map<string, number>()
  for (const row of document.rows) if (row.runId) runRows.set(row.runId, (runRows.get(row.runId) ?? 0) + 1)
  const table = useRef<HTMLTableElement>(null)

  const rows = matches ?? document.rows.map((_, index) => index)
  const start = Math.min(offset, Math.max(0, Math.ceil(rows.length / PAGE_SIZE) - 1) * PAGE_SIZE)
  const available = groups.filter(name => document.columns.some(column => fieldGroup(column) === name))
  const activeGroup = available.includes(group) ? group : 'All'
  const sourceName = document.columns.findIndex(column => column.trim().toLowerCase() === 'source name')
  const columns = document.columns.map((_, index) => index).filter(index => index !== sourceName && (activeGroup === 'All' || fieldGroup(document.columns[index]) === activeGroup))
  if (sourceName >= 0) columns.unshift(sourceName)
  const firstColumn = columns[0]

  // Matches are fixed when the search changes, so a row stays put while its cells are edited.
  const search = (value: string) => {
    const text = value.trim().toLowerCase()
    setQuery(value)
    setOffset(0)
    setMatches(text ? document.rows.flatMap((row, index) => row.values.some(cell => cell.toLowerCase().includes(text)) ? [index] : []) : null)
  }
  const goTo = useCallback((cell: SdrfCell) => {
    setQuery('')
    setMatches(null)
    setOffset(Math.floor(cell.row / PAGE_SIZE) * PAGE_SIZE)
    setTarget({ ...cell })
  }, [])

  useEffect(() => {
    if (!focus) return
    setGroup('All')
    goTo(focus)
  }, [focus, goTo])
  useEffect(() => {
    if (!target) return
    const row = table.current?.querySelector(`tr[data-row="${target.row}"]`)
    const input = row?.querySelector<HTMLInputElement>(target.column === undefined ? 'input' : `input[data-column="${target.column}"]`)
    input?.scrollIntoView?.({ block: 'center', inline: 'center' })
    input?.focus({ preventScroll: true })
  }, [target])

  return <div className="sdrf-editor">
    <div className="list-toolbar">
      <label className="table-search"><Search size={16} aria-hidden="true" /><span className="sr-only">Search samples</span><input name="search" type="search" placeholder="Search samples" value={query} onChange={event => search(event.target.value)} /></label>
      {available.length > 1 && <div className="segmented" role="group" aria-label="Columns shown">{['All', ...available].map(name => <button type="button" key={name} onClick={() => setGroup(name)} aria-pressed={activeGroup === name}>{name}</button>)}</div>}
      {!readOnly && <div className="list-toolbar-end">
        <button type="button" className="button button-secondary" onClick={() => setFilling(true)} disabled={disabled || rows.length === 0}><PaintBucket size={15} /> Fill</button>
        <button type="button" className="button button-secondary" onClick={() => setManaging(true)} disabled={disabled}><Columns3 size={15} /> Columns</button>
      </div>}
    </div>
    <div className="sdrf-table">
      {rows.length === 0 ? <p className="import-none">{query ? 'No matching samples' : 'No samples'}</p> : <div className="table-scroll" role="region" aria-label="Samples" tabIndex={0}><table ref={table}>
        <thead><tr>
          <th scope="col" className="sdrf-number"><span className="sr-only">Row</span></th>
          {columns.map(index => <th key={index} scope="col" className={index === sourceName ? 'sdrf-name' : undefined} title={document.columns[index]}>{sdrfLabel(document.columns[index])}</th>)}
          <th scope="col"><span className="sr-only">Actions</span></th>
        </tr></thead>
        <tbody>{rows.slice(start, start + PAGE_SIZE).map(rowIndex => {
          const row = document.rows[rowIndex]
          if (!row) return null
          return <tr key={row.id ?? rowIndex} data-row={rowIndex}>
            <th scope="row" className="sdrf-number">{rowIndex + 1}</th>
            {columns.map(index => {
              const messages = validation?.messages.filter(message => message.row === rowIndex && message.column === index) ?? []
              const id = `sdrf-${rowIndex}-${index}`
              return <td key={index} className={index === sourceName ? 'sdrf-name' : undefined}>
                <input name={id} data-column={index} value={row.values[index] ?? ''} onChange={event => editCell(rowIndex, index, event.target.value)} readOnly={readOnly || disabled || isFixed(document.columns[index])} title={row.values[index]} aria-label={`Row ${rowIndex + 1}, ${document.columns[index]}, column ${index + 1}`} aria-invalid={messages.some(message => message.severity === 'error')} aria-describedby={messages.length ? id : undefined} />
                {messages.length > 0 && <small id={id} className="field-error">{messages.map(message => message.message).join('. ')}</small>}
              </td>
            })}
            <td><div className="row-actions">
              {row.runId && <Link className="icon-button" to={`/projects/${document.projectId}/runs/${row.runId}`} aria-label={`Open run for row ${rowIndex + 1}`} title="Open run"><ExternalLink size={15} /></Link>}
              {!readOnly && <button type="button" className="icon-button" onClick={() => {
                addSample(rowIndex)
                goTo({ row: rowIndex + 1, column: firstColumn })
              }} aria-label={`Add a sample to the run in row ${rowIndex + 1}`} title="Add a sample to this run" disabled={disabled}><Plus size={15} /></button>}
              {!readOnly && (runRows.get(row.runId ?? '') ?? 0) > 1 && <button type="button" className="icon-button" onClick={() => setRemoving(rowIndex)} aria-label={`Remove SDRF row ${rowIndex + 1}`} title="Remove row" disabled={disabled}><Trash2 size={15} /></button>}
            </div></td>
          </tr>
        })}</tbody>
      </table></div>}
      <Pager offset={start} pageSize={PAGE_SIZE} total={rows.length} label="samples" onChange={setOffset} />
    </div>
    {removing !== null && <ConfirmDialog title={`Remove row ${removing + 1}${sourceName >= 0 && document.rows[removing]?.values[sourceName] ? `, ${document.rows[removing].values[sourceName]}` : ''}?`} action="Remove row" onClose={() => setRemoving(null)} onConfirm={async () => {
      removeRow(removing)
      setMatches(current => current && current.filter(index => index !== removing).map(index => index > removing ? index - 1 : index))
    }} />}
    {filling && <FillDialog columns={document.columns} count={rows.length} filtered={matches !== null} onFill={(column, value) => fillColumn(column, value, rows)} onClose={() => setFilling(false)} />}
    {managing && <ColumnsDialog columns={document.columns} editColumn={editColumn} addColumn={addColumn} removeColumn={removeColumn} onClose={() => setManaging(false)} />}
  </div>
}

function FillDialog({ columns, count, filtered, onFill, onClose }: { columns: string[], count: number, filtered: boolean, onFill: (column: number, value: string) => void, onClose: () => void }) {
  const choices = columns.map((name, index) => ({ name, index })).filter(({ name }) => !isFixed(name))
  const [column, setColumn] = useState(() => (choices.find(({ name }) => name.toLowerCase() === 'characteristics[organism]') ?? choices[0])?.index ?? 0)
  const [value, setValue] = useState('')
  const fill = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!value.trim()) return
    onFill(column, value.trim())
    onClose()
  }
  return <Dialog title={`Fill ${count.toLocaleString()} ${filtered ? 'found ' : ''}row${count === 1 ? '' : 's'}`} onClose={onClose}>
    <form className="modal-fields" onSubmit={fill}>
      <label><span>Column</span><select name="fillColumn" value={column} onChange={event => setColumn(Number(event.target.value))}>{choices.map(({ name, index }) => <option key={index} value={index}>{sdrfLabel(name)}</option>)}</select></label>
      <label><span>Value</span><input name="fillValue" value={value} onChange={event => setValue(event.target.value)} autoFocus /></label>
      <div className="modal-actions"><button type="button" className="button button-secondary" onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={!value.trim()}>Fill</button></div>
    </form>
  </Dialog>
}

function ColumnsDialog({ columns, editColumn, addColumn, removeColumn, onClose }: Pick<Props, 'editColumn' | 'addColumn' | 'removeColumn'> & { columns: string[], onClose: () => void }) {
  const [name, setName] = useState('')
  const [removing, setRemoving] = useState<number | null>(null)
  const add = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!name.trim()) return
    addColumn(name.trim())
    setName('')
  }
  return <Dialog title="Columns" onClose={onClose}>
    <div className="sdrf-columns">
      <form className="sdrf-column-add" onSubmit={add}>
        <label><span>New column</span><input name="column" value={name} onChange={event => setName(event.target.value)} placeholder="factor value[condition]" /></label>
        <button type="submit" className="button button-secondary" disabled={!name.trim()}>Add column</button>
      </form>
      <ul>{columns.map((column, index) => <li key={index}>{removing === index
        ? <><span>Remove {column} and its values?</span><button type="button" className="button button-ghost button-small" onClick={() => setRemoving(null)}>Keep</button><button type="button" className="button button-danger button-small" onClick={() => {
          removeColumn(index)
          setRemoving(null)
        }}>Remove column</button></>
        : <><input name={`column-${index}`} aria-label={`Column ${index + 1}`} value={column} onChange={event => editColumn(index, event.target.value)} /><button type="button" className="icon-button" onClick={() => setRemoving(index)} aria-label={`Remove column ${index + 1}, ${column}`}><Trash2 size={15} /></button></>}</li>)}</ul>
      <div className="modal-actions"><button type="button" className="button button-primary" onClick={onClose}>Done</button></div>
    </div>
  </Dialog>
}
