import { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import {
  fetchRequestWatermark,
  resolveLogoUrl,
  saveRequestWatermarkLogos,
  type WatermarkLogo,
} from '../../api/watermark'
import {
  optionalLogosForPicker,
  RequestWatermarkLogoAutosave,
  toggleOptionalLogoSelection,
  type LogoAutosaveStatus,
} from './requestWatermarkLogoAutosave'

type Props = {
  requestId: number
  visible: boolean
}

function CirclePreview({ logo }: { logo: WatermarkLogo }) {
  return (
    <div className="flex h-12 w-12 items-center justify-center overflow-hidden rounded-full border border-[var(--color-border)] bg-white">
      <img
        src={resolveLogoUrl(logo.file_url)}
        alt={logo.display_name}
        className="max-h-full max-w-full object-contain p-1"
      />
    </div>
  )
}

export function RequestWatermarkPanel({ requestId, visible }: Props) {
  const [loading, setLoading] = useState(false)
  const [saveStatus, setSaveStatus] = useState<LogoAutosaveStatus>('idle')
  const [error, setError] = useState<string | null>(null)
  const [access, setAccess] = useState<WatermarkLogo | null>(null)
  const [available, setAvailable] = useState<WatermarkLogo[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const selectedRef = useRef<number[]>([])
  const autosaveRef = useRef<RequestWatermarkLogoAutosave | null>(null)

  useEffect(() => {
    selectedRef.current = selected
  }, [selected])

  useEffect(() => {
    if (!visible) {
      autosaveRef.current = null
      return
    }

    const autosave = new RequestWatermarkLogoAutosave(
      requestId,
      (id, logoIds) => saveRequestWatermarkLogos(id, logoIds),
      {
        onStatus: (status, errorMessage) => {
          setSaveStatus(status)
          if (status === 'error') {
            setError(errorMessage || 'Save failed')
          } else if (status === 'saving' || status === 'saved') {
            setError(null)
          }
        },
        onServerSyncedIds: (ids) => {
          // Only apply when still matching the latest local intent (autosave already gates gen).
          setSelected(ids)
          selectedRef.current = ids
        },
      },
    )
    autosaveRef.current = autosave

    let cancelled = false
    setLoading(true)
    setError(null)
    setSaveStatus('idle')
    void fetchRequestWatermark(requestId)
      .then((payload) => {
        if (cancelled) return
        setAccess(payload.access_logo)
        setAvailable(optionalLogosForPicker(payload.available_logos))
        const ids = payload.selected_optional_logo_ids ?? []
        setSelected(ids)
        selectedRef.current = ids
      })
      .catch((e) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : 'Failed to load watermark logos')
          setSaveStatus('idle')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
      autosaveRef.current = null
    }
  }, [requestId, visible])

  if (!visible) return null

  function toggle(id: number) {
    const next = toggleOptionalLogoSelection(selectedRef.current, id)
    selectedRef.current = next
    setSelected(next)
    setError(null)
    autosaveRef.current?.schedule(next)
  }

  function retrySave() {
    setError(null)
    autosaveRef.current?.retry()
  }

  return (
    <section className="rounded-xl border border-[var(--color-border)] bg-white px-3 py-3">
      <h3 className="text-sm font-bold text-[var(--color-text-primary)]">Event photo watermark</h3>
      <p className="mt-1 text-xs leading-relaxed text-[var(--color-text-secondary)]">
        ACCESS is always applied. Optional organization logos save automatically when you check or
        uncheck them for this event.
      </p>

      {loading ? (
        <div className="mt-3 flex items-center gap-2 text-xs text-[var(--color-text-secondary)]">
          <Loader2 size={14} className="animate-spin" /> Loading logos…
        </div>
      ) : (
        <div className="mt-3 space-y-3">
          {access ? (
            <div className="flex items-center gap-3 rounded-lg border border-[var(--color-border)] px-2 py-2">
              <CirclePreview logo={access} />
              <div className="min-w-0 flex-1 text-sm font-semibold">{access.display_name}</div>
              <span className="text-[10px] font-bold uppercase tracking-wide text-[var(--color-accent)]">
                Required
              </span>
            </div>
          ) : null}

          <div className="space-y-2">
            {available.map((logo) => {
              const checked = selected.includes(logo.id)
              return (
                <label
                  key={logo.id}
                  className="flex cursor-pointer items-center gap-3 rounded-lg border border-[var(--color-border)] px-2 py-2"
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!logo.is_enabled}
                    onChange={() => toggle(logo.id)}
                  />
                  <CirclePreview logo={logo} />
                  <span className="min-w-0 flex-1 text-sm font-medium">{logo.display_name}</span>
                </label>
              )
            })}
            {available.length === 0 ? (
              <p className="text-xs text-[var(--color-text-secondary)]">
                No optional logos yet. Upload them under System Configuration → Media.
              </p>
            ) : null}
          </div>

          {saveStatus === 'saving' ? (
            <p className="flex items-center gap-1.5 text-xs text-[var(--color-text-secondary)]">
              <Loader2 size={12} className="animate-spin" /> Saving…
            </p>
          ) : null}
          {saveStatus === 'saved' && !error ? (
            <p className="text-xs text-emerald-700">Saved</p>
          ) : null}
          {saveStatus === 'error' ? (
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-xs text-red-600">
                Save failed{error ? `: ${error}` : ''}
              </p>
              <button
                type="button"
                className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs font-semibold text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
                onClick={() => retrySave()}
              >
                Retry
              </button>
            </div>
          ) : error ? (
            <p className="text-xs text-red-600">{error}</p>
          ) : null}
        </div>
      )}
    </section>
  )
}
