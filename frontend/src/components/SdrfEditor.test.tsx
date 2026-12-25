import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import type { SdrfDocument, SdrfValidationReport } from '../types'
import { SdrfEditor, type SdrfCell } from './SdrfEditor'

const fixture = (): SdrfDocument => ({
  id: 'sdrf', projectId: 'project', specificationVersion: '1.0', templates: [], revision: 1,
  status: 'draft', createdAt: '', updatedAt: '',
  columns: ['source name', 'characteristics[organism]', 'comment[data file]', 'comment[associated file]', 'comment[associated file]'],
  rows: Array.from({ length: 30 }, (_, index) => ({ id: `row-${index}`, position: index, runId: `run-${index}`, values: [`sample-${index}`, 'human', `run-${index}.raw`, 'first.txt', 'second.txt'] }))
})
afterEach(cleanup)

function setup({ readOnly = false, focus, validation }: { readOnly?: boolean, focus?: SdrfCell, validation?: SdrfValidationReport } = {}) {
  const changed = vi.fn()
  const addColumn = vi.fn()
  const removeColumn = vi.fn()
  function Harness() {
    const [document, setDocument] = useState(fixture)
    return <MemoryRouter><SdrfEditor document={document} readOnly={readOnly} disabled={false} focus={focus} validation={validation} editCell={(row, column, value) => {
      const next = { ...document, rows: document.rows.map((item, index) => index === row ? { ...item, values: item.values.map((cell, position) => position === column ? value : cell) } : item) }
      changed(next)
      setDocument(next)
    }} editColumn={vi.fn()} addColumn={addColumn} removeColumn={removeColumn} addRow={() => setDocument({ ...document, rows: [...document.rows, { position: document.rows.length, values: document.columns.map(() => 'not available') }] })} removeRow={index => setDocument({ ...document, rows: document.rows.filter((_, position) => position !== index) })} /></MemoryRouter>
  }
  render(<Harness />)
  return { changed, addColumn, removeColumn }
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
  expect(screen.queryByRole('button', { name: 'Add row' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Columns' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Remove SDRF row 30' })).not.toBeInTheDocument()
})

it('focuses a new row and asks before removing one', async () => {
  setup()
  fireEvent.click(screen.getByRole('button', { name: 'Add row' }))
  expect(screen.getByLabelText('Row 31, source name, column 1')).toHaveValue('not available')
  expect(screen.getByLabelText('Row 31, source name, column 1')).toHaveFocus()
  fireEvent.click(screen.getByRole('button', { name: 'Remove SDRF row 30' }))
  expect(screen.getByRole('dialog', { name: 'Remove row 30, sample-29?' })).toBeInTheDocument()
  expect(screen.getByLabelText('Row 30, source name, column 1')).toHaveValue('sample-29')
  fireEvent.click(screen.getByRole('button', { name: 'Remove row' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(screen.getByLabelText('Row 30, source name, column 1')).toHaveValue('not available')
  expect(screen.queryByLabelText('Row 31, source name, column 1')).not.toBeInTheDocument()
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
