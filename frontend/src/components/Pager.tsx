import { ChevronLeft, ChevronRight } from 'lucide-react'

export function Pager({ offset, pageSize, total, label, onChange }: {
  offset: number
  pageSize: number
  total: number
  label: string
  onChange: (offset: number) => void
}) {
  if (total <= pageSize) return null
  const last = offset + pageSize >= total
  return <nav className="pager" aria-label="Pages">
    <span role="status">{(offset + 1).toLocaleString()}–{Math.min(offset + pageSize, total).toLocaleString()} of {total.toLocaleString()} {label}</span>
    <button className="icon-button" aria-label="Previous page" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - pageSize))}><ChevronLeft size={18} /></button>
    <button className="icon-button" aria-label="Next page" disabled={last} onClick={() => onChange(offset + pageSize)}><ChevronRight size={18} /></button>
  </nav>
}
