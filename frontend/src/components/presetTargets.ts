import type { ProcessingProfile } from '../types'

export const presetTargets: Record<NonNullable<ProcessingProfile['parameters']['preset']>, string> = {
  sage: 'Sage',
  biosaur: 'Biosaur',
  blitzff: 'BlitzFF',
  casanovo: 'Casanovo (mzML)',
  casanovo_mgf: 'Casanovo (MGF)'
}
