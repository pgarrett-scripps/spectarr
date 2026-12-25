import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { ArtifactAccess } from '../types'
import { ArtifactLocation } from './ArtifactLocation'

vi.mock('../api/client', () => ({ api: { artifactAccess: vi.fn() } }))

const access: ArtifactAccess = {
  artifact_id: 'artifact-1',
  availability: 'available',
  is_directory: false,
  checked_at: '2026-09-24T12:00:00Z',
  path_scope: 'api_server',
  library_root: '/data/storage/library',
  library_relative_path: 'project/raw/run.raw',
  server_path: '/data/storage/library/project/raw/run.raw',
  download_url: '/api/v1/artifacts/artifact-1/download',
  sha256: 'abc123',
  integrity: 'checksum_recorded_not_reverified',
  usage_note: 'Read-only server path'
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('file locations', () => {
  it('shows and copies the server path and checksum', async () => {
    vi.mocked(api.artifactAccess).mockResolvedValue(access)
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    render(<ArtifactLocation artifactId="artifact-1" />)
    expect(await screen.findByText(access.server_path!)).toBeInTheDocument()
    expect(screen.getByText('abc123')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy Server path' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(access.server_path))
    expect(await screen.findByRole('status')).toHaveTextContent('Copied')
  })

  it('says how to copy when the browser blocks the clipboard', async () => {
    vi.mocked(api.artifactAccess).mockResolvedValue(access)
    vi.stubGlobal('navigator', {})
    render(<ArtifactLocation artifactId="artifact-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Copy Server path' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Select the text to copy it')
  })

  it('reports a missing file without offering a path', async () => {
    vi.mocked(api.artifactAccess).mockResolvedValue({ ...access, availability: 'missing', server_path: null, download_url: null })
    render(<ArtifactLocation artifactId="artifact-1" />)
    expect(await screen.findByText('This file is missing from storage.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy Server path' })).not.toBeInTheDocument()
  })

  it('shows an API error without inventing a path', async () => {
    vi.mocked(api.artifactAccess).mockRejectedValue(new Error('File lookup failed'))
    render(<ArtifactLocation artifactId="artifact-1" />)
    expect(await screen.findByText('File lookup failed')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy Server path' })).not.toBeInTheDocument()
  })
})
