import type { Job } from '../types'

export function jobLabel(job: Pick<Job, 'kind' | 'outputFormat'>): string {
  switch (job.kind) {
    case 'convert': return job.outputFormat ? `Convert to ${job.outputFormat}` : 'Convert'
    case 'extract_metadata': return 'Index spectra'
    case 'import':
    case 'ingest': return 'Import'
    case 'verify': return 'Verify file'
    case 'preview': return 'Preview'
    case 'index': return 'Index'
  }
}
