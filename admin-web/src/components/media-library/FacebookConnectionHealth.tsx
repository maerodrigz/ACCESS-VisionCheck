import { Loader2, RefreshCw } from 'lucide-react'
import type { FacebookConfigStatus, FacebookConnectionHealthInfo } from '../../api/eventMedia'

export function sanitizeFacebookHealthError(message: string | null | undefined): string | null {
  if (!message) return null
  const text = String(message)
    .replace(/EAA[A-Za-z0-9]+/g, '[redacted-token]')
    .replace(/(access_token|token|secret)=([^&\s]+)/gi, '$1=[redacted]')
    .replace(/bearer\s+[A-Za-z0-9._\-]+/gi, 'Bearer [redacted]')
    .trim()
  return text ? text.slice(0, 500) : null
}

export function facebookConnectionDisplayStatus(
  config: FacebookConfigStatus | null | undefined,
  liveVerified: boolean,
): 'connected' | 'failed' | 'unknown' | 'disconnected' {
  if (!config) return 'unknown'
  if (!config.page_id_set && !config.access_token_set) return 'disconnected'
  if (!liveVerified) return 'unknown'
  if (config.page_token_valid === true && config.health?.last_ok !== false) return 'connected'
  return 'failed'
}

export function facebookConnectionStatusLabel(status: string): string {
  switch (status) {
    case 'connected':
      return 'Connected'
    case 'failed':
      return 'Failed'
    case 'disconnected':
      return 'Disconnected'
    default:
      return 'Unknown'
  }
}

function statusClass(status: string): string {
  switch (status) {
    case 'connected':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
    case 'failed':
      return 'bg-rose-500/15 text-rose-200 border-rose-500/30'
    case 'disconnected':
      return 'bg-rose-500/15 text-rose-200 border-rose-500/30'
    default:
      return 'bg-slate-500/15 text-slate-300 border-slate-500/30'
  }
}

function formatWhen(iso: string | null | undefined): string {
  if (!iso) return 'Not verified yet'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return 'Not verified yet'
  return d.toLocaleString()
}

type Props = {
  config: FacebookConfigStatus | null
  checking: boolean
  liveVerified: boolean
  checkError?: string | null
  onCheckConnection: () => void
}

export function FacebookConnectionHealth({
  config,
  checking,
  liveVerified,
  checkError,
  onCheckConnection,
}: Props) {
  const health: FacebookConnectionHealthInfo | undefined = config?.health
  const status = facebookConnectionDisplayStatus(config, liveVerified)
  const liveName = liveVerified
    ? health?.page_name || config?.token_check?.token_subject_name || null
    : null
  const liveId = liveVerified
    ? health?.page_id || config?.token_check?.token_subject_id || null
    : null
  const expiry =
    liveVerified && health?.expiry_label
      ? health.expiry_label
      : liveVerified && health?.expiry_visibility === 'never'
        ? 'Never (confirmed by Meta)'
        : 'Expiration not confirmed'
  const errorText =
    sanitizeFacebookHealthError(checkError) ||
    (liveVerified ? sanitizeFacebookHealthError(health?.last_error) : null) ||
    (liveVerified ? sanitizeFacebookHealthError(config?.token_check?.reason) : null)

  return (
    <div className="rounded-[var(--card-radius)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 md:p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-bold text-[var(--color-text-primary)]">Facebook Connection Health</h3>
            <span
              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${statusClass(status)}`}
            >
              {checking ? 'Checking' : facebookConnectionStatusLabel(status)}
            </span>
          </div>
          <p className="text-xs text-[var(--color-text-muted)]">
            Check Connection asks Meta with the current server token. Cached status alone is not treated as Connected.
          </p>
        </div>
        <button
          type="button"
          onClick={onCheckConnection}
          disabled={checking}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-1.5 text-xs font-semibold text-[var(--color-text-primary)] hover:bg-[var(--color-surface-2)] disabled:opacity-60"
        >
          {checking ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
          {checking ? 'Checking…' : 'Check Connection'}
        </button>
      </div>

      {checking ? (
        <p className="mt-3 text-xs text-[var(--color-text-secondary)]">Validating the Page token with Meta…</p>
      ) : null}

      <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <dt className="text-[var(--color-text-muted)]">Page name</dt>
          <dd className="font-medium text-[var(--color-text-primary)]">
            {liveName || (liveVerified ? 'N/A' : 'Check connection to confirm')}
          </dd>
        </div>
        <div>
          <dt className="text-[var(--color-text-muted)]">Page ID</dt>
          <dd className="font-mono text-[var(--color-text-primary)]">
            {liveId || (liveVerified ? 'N/A' : 'Check connection to confirm')}
          </dd>
        </div>
        <div>
          <dt className="text-[var(--color-text-muted)]">Last successful verification</dt>
          <dd className="text-[var(--color-text-primary)]">
            {liveVerified && health?.last_ok
              ? formatWhen(health.last_verified_at)
              : liveVerified && health?.last_verified_at
                ? `Last check ${formatWhen(health.last_verified_at)} (failed)`
                : 'Not verified this session'}
          </dd>
        </div>
        <div>
          <dt className="text-[var(--color-text-muted)]">Token expiration</dt>
          <dd className="text-[var(--color-text-primary)]">{expiry}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-[var(--color-text-muted)]">Last verification error</dt>
          <dd className="text-[var(--color-text-primary)]">{errorText || 'None'}</dd>
        </div>
      </dl>
    </div>
  )
}
