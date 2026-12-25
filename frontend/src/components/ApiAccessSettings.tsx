import { ExternalLink, Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api } from '../api/client'
import { useResource } from '../api/useResource'
import { useAuth } from '../auth/AuthContext'
import type { ApiToken, WebhookDelivery, WebhookDestination } from '../types'
import { CopyField } from './CopyField'
import { formatRelativeDate } from './Data'
import { ConfirmDialog, Dialog } from './Dialog'
import { ApiErrorBanner, Panel } from './Page'
import { Switch } from './Switch'

const scopeLabels: Record<string, string> = {
  'library:read': 'Read library',
  'library:write': 'Edit library',
  'jobs:read': 'View jobs',
  'jobs:write': 'Manage jobs',
  'agents:write': 'Upload from instruments',
  admin: 'Full access',
  '*': 'Full access'
}
const offeredScopes = ['library:read', 'library:write', 'jobs:write', 'agents:write']

const eventLabels: Record<string, string> = {
  'artifact.ready': 'File ready',
  'artifact.metadata_extracted': 'File indexed'
}

export function ApiAccessSettings() {
  const isAdmin = useAuth().user?.role === 'admin'
  return <>
    <Addresses />
    <Tokens />
    {isAdmin && <Webhooks />}
  </>
}

function Addresses() {
  const health = useResource(api.systemHealth, null)
  const origin = window.location.origin
  const defaultMcpUrl = new URL('/mcp', origin)
  defaultMcpUrl.port = '8281'
  return <>
    {health.error && <ApiErrorBanner message={health.error} onRetry={health.refresh} />}
    <Panel title="Addresses" actions={<a className="button button-ghost button-small" href={`${origin}/docs`} target="_blank" rel="noreferrer">API docs <ExternalLink size={14} /></a>}>
      <CopyField label="API URL" value={`${origin}/api/v1`} />
      <CopyField label="MCP URL" value={health.data?.mcpPublicUrl || defaultMcpUrl.href} disabled={health.loading || Boolean(health.error)} />
    </Panel>
  </>
}

function Tokens() {
  const tokens = useResource<ApiToken[]>(api.tokens, [])
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<ApiToken | null>(null)
  return <>
    {tokens.error && <ApiErrorBanner message={tokens.error} onRetry={tokens.refresh} />}
    <Panel className="table-panel" title="API tokens" actions={<button className="button button-primary button-small" onClick={() => setCreating(true)}><Plus size={14} /> Create token</button>}>
      {tokens.data.length === 0 ? !tokens.loading && !tokens.error && <p className="settings-empty">No tokens</p> : <div className="table-scroll" role="region" aria-label="API tokens" tabIndex={0}><table className="tokens-table stacked-table">
        <caption className="sr-only">API tokens</caption>
        <thead><tr><th scope="col">Name</th><th scope="col">Can</th><th scope="col">Last used</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{tokens.data.map(token => <tr key={token.id}>
          <td><strong>{token.name}</strong></td>
          <td data-label="Can">{[...new Set(token.scopes.map(scope => scopeLabels[scope] ?? scope))].join(', ')}</td>
          <td className="muted-cell" data-label="Last used">{token.lastUsedAt ? <time dateTime={token.lastUsedAt} title={new Date(token.lastUsedAt).toLocaleString()}>{formatRelativeDate(token.lastUsedAt)}</time> : 'Never'}</td>
          <td className="row-action"><button className="button button-ghost button-small" aria-label={`Revoke ${token.name}`} onClick={() => setRevoking(token)}>Revoke</button></td>
        </tr>)}</tbody>
      </table></div>}
    </Panel>
    {creating && <CreateTokenDialog onClose={() => setCreating(false)} onCreated={tokens.refresh} />}
    {revoking && <ConfirmDialog title={`Revoke ${revoking.name}?`} message="Anything using this token stops working." action="Revoke token" onConfirm={() => api.deleteToken(revoking.id).then(tokens.refresh)} onClose={() => setRevoking(null)} />}
  </>
}

function CreateTokenDialog({ onClose, onCreated }: { onClose: () => void, onCreated: () => void }) {
  const [secret, setSecret] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    const scopes = form.getAll('scopes').map(String)
    if (scopes.length === 0) {
      setError('Choose what the token can do')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const token = await api.createToken(String(form.get('name')), scopes)
      setSecret(token.token ?? '')
      onCreated()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not create the token')
    } finally {
      setSubmitting(false)
    }
  }
  if (secret !== null) return <SecretDialog title="Token created" label="Token" secret={secret} note="This token is shown only once." onClose={onClose} />
  return <Dialog title="Create token" busy={submitting} onClose={onClose}>
    <form onSubmit={event => void create(event)}><fieldset className="modal-fields form-fields" disabled={submitting}>
      <label><span>Name</span><input name="name" required autoFocus /></label>
      <fieldset className="choice-fieldset"><legend>Can</legend>{offeredScopes.map(scope => <label className="check-field" key={scope}><input type="checkbox" name="scopes" value={scope} defaultChecked={scope === 'library:read'} /><span>{scopeLabels[scope]}</span></label>)}</fieldset>
    </fieldset>
    {error && <div className="modal-error" role="alert">{error}</div>}
    <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting}>Create token</button></div></form>
  </Dialog>
}

function SecretDialog({ title, label, secret, note, onClose }: { title: string, label: string, secret: string, note: string, onClose: () => void }) {
  return <Dialog title={title} onClose={onClose}>
    <div className="modal-fields">
      <CopyField label={label} value={secret} />
      <p>{note}</p>
      <div className="modal-actions"><button type="button" className="button button-primary" onClick={onClose}>Done</button></div>
    </div>
  </Dialog>
}

function Webhooks() {
  const webhooks = useResource<WebhookDestination[]>(api.webhooks, [])
  const deliveries = useResource<WebhookDelivery[]>(api.webhookDeliveries, [])
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<WebhookDestination | null>(null)
  const [updating, setUpdating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const refresh = () => {
    webhooks.refresh()
    deliveries.refresh()
  }
  const toggle = async (webhook: WebhookDestination, enabled: boolean) => {
    setUpdating(true)
    setError(null)
    try {
      await api.updateWebhook(webhook.id, enabled)
      refresh()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not update the webhook')
    } finally {
      setUpdating(false)
    }
  }
  return <>
    {webhooks.error && <ApiErrorBanner message={webhooks.error} onRetry={webhooks.refresh} />}
    <Panel className="table-panel" title="Webhooks" actions={<button className="button button-primary button-small" onClick={() => setCreating(true)}><Plus size={14} /> Add webhook</button>}>
      {error && <div className="modal-error" role="alert">{error}</div>}
      {webhooks.data.length === 0 ? !webhooks.loading && !webhooks.error && <p className="settings-empty">No webhooks</p> : <div className="table-scroll" role="region" aria-label="Webhooks" tabIndex={0}><table className="webhooks-table stacked-table">
        <caption className="sr-only">Webhooks</caption>
        <thead><tr><th scope="col">Name</th><th scope="col">Sent when</th><th scope="col">Status</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{webhooks.data.map(webhook => <tr key={webhook.id}>
          <td><strong>{webhook.name}</strong><small>{webhook.url}</small></td>
          <td data-label="Sent when">{webhook.eventFilters.map(event => eventLabels[event] ?? event).join(', ') || 'Anything happens'}</td>
          <td><Switch label={webhook.name} checked={webhook.enabled} disabled={updating} onChange={enabled => void toggle(webhook, enabled)} /></td>
          <td className="row-action"><button className="button button-ghost button-small" aria-label={`Delete ${webhook.name}`} disabled={updating} onClick={() => setDeleting(webhook)}>Delete</button></td>
        </tr>)}</tbody>
      </table></div>}
    </Panel>
    {deliveries.error && <ApiErrorBanner message={deliveries.error} onRetry={deliveries.refresh} />}
    {deliveries.data.length > 0 && <Panel className="table-panel" title="Recent deliveries">
      <div className="table-scroll" role="region" aria-label="Recent deliveries" tabIndex={0}><table>
        <caption className="sr-only">Recent deliveries</caption>
        <thead><tr><th scope="col">Webhook</th><th scope="col">Result</th><th scope="col">Time</th></tr></thead>
        <tbody>{deliveries.data.slice(0, 5).map(delivery => <tr key={delivery.id}>
          <td>{webhooks.data.find(webhook => webhook.id === delivery.destinationId)?.name}</td>
          <td><DeliveryResult delivery={delivery} /></td>
          <td className="muted-cell"><time dateTime={delivery.createdAt} title={new Date(delivery.createdAt).toLocaleString()}>{formatRelativeDate(delivery.createdAt)}</time></td>
        </tr>)}</tbody>
      </table></div>
    </Panel>}
    {creating && <AddWebhookDialog onClose={() => setCreating(false)} onCreated={refresh} />}
    {deleting && <ConfirmDialog title={`Delete ${deleting.name}?`} action="Delete webhook" onConfirm={() => api.deleteWebhook(deleting.id).then(refresh)} onClose={() => setDeleting(null)} />}
  </>
}

function DeliveryResult({ delivery }: { delivery: WebhookDelivery }) {
  if (delivery.status === 'delivered') return <span className="status-badge status-ready">Delivered</span>
  if (delivery.status !== 'failed' && !delivery.lastError) return <span className="status-badge status-queued">Waiting</span>
  return <><span className={`status-badge ${delivery.status === 'failed' ? 'status-failed' : 'status-warning'}`}>{delivery.status === 'failed' ? 'Failed' : 'Retrying'}</span><small>{delivery.lastError ?? (delivery.responseStatus ? `HTTP ${delivery.responseStatus}` : '')}</small></>
}

function AddWebhookDialog({ onClose, onCreated }: { onClose: () => void, onCreated: () => void }) {
  const [secret, setSecret] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    const eventFilters = form.getAll('events').map(String)
    if (eventFilters.length === 0) {
      setError('Choose when to send')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const webhook = await api.createWebhook({ name: String(form.get('name')), url: String(form.get('url')), eventFilters })
      onCreated()
      if (webhook.signingSecret) setSecret(webhook.signingSecret)
      else onClose()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not add the webhook')
    } finally {
      setSubmitting(false)
    }
  }
  if (secret !== null) return <SecretDialog title="Webhook added" label="Signing secret" secret={secret} note="This secret is shown only once." onClose={onClose} />
  return <Dialog title="Add webhook" busy={submitting} onClose={onClose}>
    <form onSubmit={event => void create(event)}><fieldset className="modal-fields form-fields" disabled={submitting}>
      <label><span>Name</span><input name="name" required autoFocus /></label>
      <label><span>URL</span><input name="url" type="url" required placeholder="https://" /></label>
      <fieldset className="choice-fieldset"><legend>Send when</legend>{Object.entries(eventLabels).map(([value, label]) => <label className="check-field" key={value}><input type="checkbox" name="events" value={value} defaultChecked /><span>{label}</span></label>)}</fieldset>
    </fieldset>
    {error && <div className="modal-error" role="alert">{error}</div>}
    <div className="modal-actions"><button type="button" className="button button-secondary" disabled={submitting} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={submitting}>Add webhook</button></div></form>
  </Dialog>
}
