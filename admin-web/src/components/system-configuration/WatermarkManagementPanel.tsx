import { useEffect, useRef, useState } from 'react'
import { ImagePlus, Loader2, Trash2 } from 'lucide-react'
import { AdminErrorBanner } from '../AdminAlert'
import {
  deleteWatermarkLogo,
  fetchWatermarkLogos,
  resolveLogoUrl,
  saveWatermarkSettings,
  updateWatermarkLogo,
  uploadWatermarkLogo,
  type WatermarkLogo,
  type WatermarkSettings,
} from '../../api/watermark'

const ACCEPT = 'image/png,image/jpeg,image/webp'

function CirclePreview({ url, name }: { url: string; name: string }) {
  return (
    <div
      className="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-full border border-[var(--color-border)] bg-white"
      title={name}
    >
      <img src={url} alt={name} className="max-h-full max-w-full object-contain p-1.5" />
    </div>
  )
}

export function WatermarkManagementPanel() {
  const inputRef = useRef<HTMLInputElement>(null)
  const [logos, setLogos] = useState<WatermarkLogo[]>([])
  const [settings, setSettings] = useState<WatermarkSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [displayName, setDisplayName] = useState('')
  const [saveMsg, setSaveMsg] = useState<string | null>(null)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const payload = await fetchWatermarkLogos()
      setLogos(payload.logos)
      setSettings(payload.settings)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load watermark settings')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  async function handleUpload(file: File) {
    const name = displayName.trim() || file.name.replace(/\.[^.]+$/, '')
    setBusy(true)
    setError(null)
    setSaveMsg(null)
    try {
      await uploadWatermarkLogo(file, name)
      setDisplayName('')
      await load()
      setSaveMsg('Logo uploaded.')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Logo upload failed')
    } finally {
      setBusy(false)
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  async function toggleEnabled(logo: WatermarkLogo) {
    if (!logo.can_disable) return
    setBusy(true)
    setError(null)
    try {
      await updateWatermarkLogo(logo.id, { is_enabled: !logo.is_enabled })
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update logo')
    } finally {
      setBusy(false)
    }
  }

  async function renameLogo(logo: WatermarkLogo) {
    const next = window.prompt('Display name', logo.display_name)
    if (next == null) return
    setBusy(true)
    setError(null)
    try {
      await updateWatermarkLogo(logo.id, { display_name: next })
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not rename logo')
    } finally {
      setBusy(false)
    }
  }

  async function removeLogo(logo: WatermarkLogo) {
    if (!logo.deletable) return
    if (!window.confirm(`Delete logo "${logo.display_name}"?`)) return
    setBusy(true)
    setError(null)
    try {
      await deleteWatermarkLogo(logo.id)
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not delete logo')
    } finally {
      setBusy(false)
    }
  }

  async function saveSettings(patch: Partial<WatermarkSettings>) {
    if (!settings) return
    setBusy(true)
    setError(null)
    setSaveMsg(null)
    try {
      const next = await saveWatermarkSettings(patch)
      setSettings(next)
      setSaveMsg('Watermark settings saved.')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save settings')
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
        <Loader2 size={16} className="animate-spin" /> Loading watermark settings…
      </div>
    )
  }

  return (
    <div className="space-y-5">
      <div>
        <div className="sys-config__label">Event photo watermark</div>
        <span className="sys-config__hint">
          ACCESS is always included. Upload optional school or organization logos, then choose them
          per Documentation Request. Logos render in equal circular frames with contain scaling.
        </span>
      </div>

      {error ? <AdminErrorBanner>{error}</AdminErrorBanner> : null}
      {saveMsg ? (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {saveMsg}
        </div>
      ) : null}

      {settings ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex items-center gap-2 text-sm text-[var(--color-text-primary)]">
            <input
              type="checkbox"
              checked={settings.enabled}
              disabled={busy}
              onChange={(e) => void saveSettings({ enabled: e.target.checked })}
            />
            Automatic watermarking enabled
          </label>
          <div className="sys-config__field">
            <label className="sys-config__label" htmlFor="wm-placement">
              Placement
            </label>
            <select
              id="wm-placement"
              className="sys-config__input"
              value={settings.placement}
              disabled={busy}
              onChange={(e) => void saveSettings({ placement: e.target.value })}
            >
              <option value="bottom_right">Bottom right</option>
              <option value="bottom_left">Bottom left</option>
              <option value="bottom_center">Bottom center</option>
            </select>
          </div>
          <div className="sys-config__field">
            <label className="sys-config__label" htmlFor="wm-diameter">
              Circle size (px)
            </label>
            <input
              id="wm-diameter"
              className="sys-config__input"
              type="number"
              min={48}
              max={256}
              value={settings.logo_diameter_px}
              disabled={busy}
              onBlur={(e) => void saveSettings({ logo_diameter_px: Number(e.target.value) })}
              onChange={(e) =>
                setSettings({ ...settings, logo_diameter_px: Number(e.target.value) })
              }
            />
          </div>
          <div className="sys-config__field">
            <label className="sys-config__label" htmlFor="wm-spacing">
              Spacing (px)
            </label>
            <input
              id="wm-spacing"
              className="sys-config__input"
              type="number"
              min={4}
              max={64}
              value={settings.spacing_px}
              disabled={busy}
              onBlur={(e) => void saveSettings({ spacing_px: Number(e.target.value) })}
              onChange={(e) => setSettings({ ...settings, spacing_px: Number(e.target.value) })}
            />
          </div>
          <div className="sys-config__field">
            <label className="sys-config__label" htmlFor="wm-opacity">
              Opacity
            </label>
            <input
              id="wm-opacity"
              className="sys-config__input"
              type="number"
              min={0.3}
              max={1}
              step={0.05}
              value={settings.opacity}
              disabled={busy}
              onBlur={(e) => void saveSettings({ opacity: Number(e.target.value) })}
              onChange={(e) => setSettings({ ...settings, opacity: Number(e.target.value) })}
            />
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={settings.circle_background}
              disabled={busy}
              onChange={(e) => void saveSettings({ circle_background: e.target.checked })}
            />
            Soft circular background
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={settings.show_circle_border}
              disabled={busy}
              onChange={(e) => void saveSettings({ show_circle_border: e.target.checked })}
            />
            Subtle circle border
          </label>
        </div>
      ) : null}

      <div className="space-y-2">
        <div className="sys-config__label">Logo library</div>
        <ul className="space-y-2">
          {logos.map((logo) => (
            <li
              key={logo.id}
              className="flex flex-wrap items-center gap-3 rounded-xl border border-[var(--color-border)] bg-white px-3 py-2"
            >
              <CirclePreview url={resolveLogoUrl(logo.file_url)} name={logo.display_name} />
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold text-[var(--color-text-primary)]">
                  {logo.display_name}
                  {logo.slug === 'access' ? (
                    <span className="ml-2 rounded-full bg-[var(--color-accent)]/10 px-2 py-0.5 text-[10px] font-bold uppercase text-[var(--color-accent)]">
                      Required
                    </span>
                  ) : null}
                </div>
                <div className="text-xs text-[var(--color-text-secondary)]">
                  {logo.slug} · {logo.is_enabled ? 'Enabled' : 'Disabled'}
                  {logo.is_builtin ? ' · Built-in' : ''}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className="sys-config__btn sys-config__btn--ghost"
                  disabled={busy}
                  onClick={() => void renameLogo(logo)}
                >
                  Rename
                </button>
                {logo.can_disable ? (
                  <button
                    type="button"
                    className="sys-config__btn sys-config__btn--ghost"
                    disabled={busy}
                    onClick={() => void toggleEnabled(logo)}
                  >
                    {logo.is_enabled ? 'Disable' : 'Enable'}
                  </button>
                ) : null}
                {logo.deletable ? (
                  <button
                    type="button"
                    className="sys-config__btn sys-config__btn--ghost"
                    disabled={busy}
                    onClick={() => void removeLogo(logo)}
                    aria-label={`Delete ${logo.display_name}`}
                  >
                    <Trash2 size={14} />
                  </button>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      </div>

      <div className="rounded-xl border border-dashed border-[var(--color-border)] p-3">
        <div className="sys-config__label">Upload organization logo</div>
        <span className="sys-config__hint">
          Prefer transparent PNG. JPG or WEBP also accepted. Max 5 MB.
        </span>
        <div className="mt-2 flex flex-wrap items-end gap-2">
          <div className="sys-config__field min-w-[180px] flex-1">
            <label className="sys-config__label" htmlFor="wm-logo-name">
              Display name
            </label>
            <input
              id="wm-logo-name"
              className="sys-config__input"
              value={displayName}
              disabled={busy}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="e.g. Partner College"
            />
          </div>
          <button
            type="button"
            className="sys-config__btn sys-config__btn--primary inline-flex items-center gap-2"
            disabled={busy}
            onClick={() => inputRef.current?.click()}
          >
            {busy ? <Loader2 size={16} className="animate-spin" /> : <ImagePlus size={16} />}
            Choose file
          </button>
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) void handleUpload(file)
            }}
          />
        </div>
      </div>
    </div>
  )
}
