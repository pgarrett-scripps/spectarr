import type { SpectrumSummary, SpxtacularSpectrum } from '../types'

export function formatCharge(charge: number, polarity?: string | null): string {
  const negative = charge < 0 || polarity?.toLowerCase().startsWith('neg')
  return `${Math.abs(charge)}${negative ? '-' : '+'}`
}

export function formatMinutes(seconds: number | null | undefined): string {
  return seconds === null || seconds === undefined ? '' : (seconds / 60).toFixed(2)
}

export function formatIntensity(value: number | null | undefined): string {
  return value === null || value === undefined ? '' : value === 0 ? '0' : value >= 1e4 || value < 0.01 ? value.toExponential(1).replace('e+', 'e') : value.toLocaleString(undefined, { maximumFractionDigits: 2 })
}

export function niceTicks(minimum: number, maximum: number, count: number): number[] {
  const span = maximum - minimum
  if (!(span > 0) || count < 1) return [minimum]
  const rough = span / count
  const magnitude = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map(value => value * magnitude).find(value => value >= rough) ?? magnitude * 10
  const ticks: number[] = []
  for (let index = Math.ceil(minimum / step); index * step <= maximum; index += 1) ticks.push(Number((index * step).toPrecision(12)))
  return ticks
}

export function spectrumTitle(item: SpectrumSummary): string {
  return item.scan_number === null ? item.native_id ?? `Spectrum ${item.index + 1}` : `Scan ${item.scan_number.toLocaleString()}`
}

export function precursorLabel(spectrum: SpxtacularSpectrum): string | null {
  const precursors = spectrum.metadata.precursors ?? []
  const mz = precursors[0]?.precursor_mz ?? precursors[0]?.mz
  if (mz === null || mz === undefined) return null
  const charge = precursors[0].charge ? ` (${formatCharge(precursors[0].charge, spectrum.metadata.polarity)})` : ''
  return `${mz.toFixed(4)}${charge}${precursors.length > 1 ? ` +${precursors.length - 1}` : ''}`
}
