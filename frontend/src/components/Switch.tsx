export function Switch({ label, checked, disabled = false, onChange }: { label: string, checked: boolean, disabled?: boolean, onChange: (checked: boolean) => void }) {
  return <button type="button" className="switch" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}><i aria-hidden="true" /><span aria-hidden="true">{checked ? 'On' : 'Off'}</span></button>
}
