import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import type { SdrfDocument, SdrfValidationReport } from '../types'
import { SdrfEditor, type SdrfCell } from './SdrfEditor'

const fixture = (): SdrfDocument => ({
  projectId: 'project', templates: [], status: 'draft', filename: 'study.sdrf.tsv', imports: [],
  columns: ['source name', 'characteristics[organism]', 'comment[data file]', 'comment[associated file]', 'comment[associated file]'],
  rows: Array.from({ length: 30 }, (_, index) => ({ id: `row-${index}`, position: index, runId: `run-${index}`, values: [`sample-${index}`, 'human', `run-${index}.raw`, 'first.txt', 'second.txt'] }))
})
afterEach(cleanup)

function setup({ readOnly = false, focus, validation }: { readOnly?: boolean, focus?: SdrfCell, validation?: SdrfValidationReport } = {}) {
  const changed = vi.fn()
  const addColumn = vi.fn()
  const removeColumn = vi.fn()
  const fillColumn = vi.fn()
  function Harness() {
    const [document, setDocument] = useState(fixture)
    return <MemoryRouter><SdrfEditor document={document} readOnly={readOnly} disabled={false} focus={focus} validation={validation} editCell={(row, column, value) => {
      const next = { ...document, rows: document.rows.map((item, index) => index === row ? { ...item, values: item.values.map((cell, position) => position === column ? value : cell) } : item) }
      changed(next)
      setDocument(next)
    }} editColumn={vi.fn()} addColumn={addColumn} removeColumn={removeColumn} fillColumn={fillColumn} addSample={index => setDocument({ ...document, rows: [...document.rows.slice(0, index + 1), { position: index + 1, runId: document.rows[index].runId, values: ['', ...document.rows[index].values.slice(1)] }, ...document.rows.slice(index + 1)] })} removeRow={index => setDocument({ ...document, rows: document.rows.filter((_, position) => position !== index) })} /></MemoryRouter>
  }
  render(<Harness />)
  return { changed, addColumn, removeColumn, fillColumn }
}

it('edits a duplicate column in a found row without changing mapping or the other duplicate', () => {
  const { changed } = setup()
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: 'run-22.raw' } })
  expect(screen.queryByLabelText('Row 1, source name, column 1')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Acquisition' }))
  expect(screen.queryByLabelText('Row 23, characteristics[organism], column 2')).not.toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Row 23, comment[associated file], column 5'), { target: { value: 'updated.txt' } })
  const document = changed.mock.calls[0][0] as SdrfDocument
  expect(document.rows[22]).toMatchObject({ runId: 'run-22', values: ['sample-22', 'human', 'run-22.raw', 'first.txt', 'updated.txt'] })
  expect(document.rows[0].values[4]).toBe('second.txt')
  expect(screen.getByRole('link', { name: 'Open run for row 23' })).toHaveAttribute('href', '/projects/project/runs/run-22')
})

it('keeps a found row on screen while the matching value is being edited', () => {
  setup()
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: 'sample-22' } })
  const cell = screen.getByLabelText('Row 23, source name, column 1')
  cell.focus()
  fireEvent.change(cell, { target: { value: 'renamed' } })
  expect(screen.getByLabelText('Row 23, source name, column 1')).toBe(cell)
  expect(cell).toHaveFocus()
  expect(cell).toHaveValue('renamed')
})

it('lets viewers page and search while edits stay unavailable', () => {
  setup({ readOnly: true })
  expect(screen.queryByLabelText('Row 30, source name, column 1')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
  expect(screen.getByLabelText('Row 30, source name, column 1')).toHaveAttribute('readonly')
  expect(screen.queryByRole('button', { name: 'Add a sample to the run in row 30' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Fill' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Columns' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Remove SDRF row 30' })).not.toBeInTheDocument()
})

it('adds a second sample to a run and only then offers to remove one', async () => {
  setup()
  expect(screen.queryByRole('button', { name: 'Remove SDRF row 2' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Add a sample to the run in row 2' }))
  expect(screen.getByLabelText('Row 3, source name, column 1')).toHaveValue('')
  expect(screen.getByLabelText('Row 3, source name, column 1')).toHaveFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Remove SDRF row 2' }))
  expect(screen.getByRole('dialog', { name: 'Remove row 2, sample-1?' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Remove row' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByLabelText('Row 2, source name, column 1')).toHaveValue('')
  expect(screen.queryByRole('button', { name: 'Remove SDRF row 2' })).not.toBeInTheDocument()
})

it('fills a column for the rows that a search found', () => {
  const { fillColumn } = setup()
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: 'sample-2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Fill' }))
  const dialog = screen.getByRole('dialog', { name: 'Fill 11 found rows' })
  expect(screen.queryByRole('option', { name: 'data file' })).not.toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Value'), { target: { value: 'homo sapiens' } })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Fill' }))
  expect(fillColumn).toHaveBeenCalledWith(1, 'homo sapiens', [2, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29])
})

it('shows an empty search result and restores the rows when it is cleared', () => {
  setup()
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: 'missing-value' } })
  expect(screen.getByText('No matching samples')).toBeVisible()
  expect(screen.queryByLabelText('Row 1, source name, column 1')).not.toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Search samples'), { target: { value: '' } })
  expect(screen.getByLabelText('Row 1, source name, column 1')).toHaveValue('sample-0')
})

it('jumps to a cell on another page and shows its message', () => {
  setup({ focus: { row: 28, column: 1 }, validation: { valid: false, engine: '', ontology: false, errorCount: 1, warningCount: 0, messages: [{ severity: 'error', code: 'x', message: 'Unknown organism', row: 28, column: 1 }] } })
  const cell = screen.getByLabelText('Row 29, characteristics[organism], column 2')
  expect(cell).toHaveFocus()
  expect(cell).toHaveAttribute('aria-invalid', 'true')
  expect(cell).toHaveAccessibleDescription('Unknown organism')
})

it('adds a named column and confirms before removing one', () => {
  const { addColumn, removeColumn } = setup()
  fireEvent.click(screen.getByRole('button', { name: 'Columns' }))
  expect(screen.getByRole('button', { name: 'Add column' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('New column'), { target: { value: ' factor value[dose] ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Add column' }))
  expect(addColumn).toHaveBeenCalledWith('factor value[dose]')
  fireEvent.click(screen.getByRole('button', { name: 'Remove column 2, characteristics[organism]' }))
  expect(removeColumn).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Remove column' }))
  expect(removeColumn).toHaveBeenCalledWith(1)
})
