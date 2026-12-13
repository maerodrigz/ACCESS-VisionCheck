/** Pure helpers + serialized autosave for per-request optional watermark logos. */

export function dedupeLogoIds(ids: number[]): number[] {
  const out: number[] = []
  const seen = new Set<number>()
  for (const raw of ids) {
    const id = Number(raw)
    if (!Number.isFinite(id) || seen.has(id)) continue
    seen.add(id)
    out.push(id)
  }
  return out
}

export function toggleOptionalLogoSelection(selectedIds: number[], logoId: number): number[] {
  const id = Number(logoId)
  const current = dedupeLogoIds(selectedIds)
  if (current.includes(id)) {
    return current.filter((x) => x !== id)
  }
  return [...current, id]
}

export function optionalLogosForPicker<T extends { slug: string; can_disable: boolean }>(
  logos: T[],
): T[] {
  return logos.filter((l) => l.slug !== 'access' && l.can_disable !== false)
}

export type LogoAutosaveStatus = 'idle' | 'saving' | 'saved' | 'error'

export type LogoAutosaveSaveResult = {
  selected_optional_logo_ids: number[]
}

export type LogoAutosaveCallbacks = {
  onStatus: (status: LogoAutosaveStatus, errorMessage?: string | null) => void
  /** Called only when the response matches the latest scheduled selection. */
  onServerSyncedIds?: (ids: number[]) => void
}

/**
 * Coalesces rapid checkbox changes into serialized PUTs.
 * Newer selections always win; stale responses are ignored.
 */
export class RequestWatermarkLogoAutosave {
  private generation = 0
  private latestIds: number[] = []
  private inFlight = false
  private needsAnotherPass = false
  private readonly requestId: number
  private readonly saveFn: (
    requestId: number,
    logoIds: number[],
  ) => Promise<LogoAutosaveSaveResult>
  private readonly callbacks: LogoAutosaveCallbacks

  constructor(
    requestId: number,
    saveFn: (requestId: number, logoIds: number[]) => Promise<LogoAutosaveSaveResult>,
    callbacks: LogoAutosaveCallbacks,
  ) {
    this.requestId = requestId
    this.saveFn = saveFn
    this.callbacks = callbacks
  }

  getLatestIds(): number[] {
    return [...this.latestIds]
  }

  /** Queue a save for the current checkbox selection (deduped). */
  schedule(selectedIds: number[]): void {
    this.latestIds = dedupeLogoIds(selectedIds)
    this.generation += 1
    void this.pump()
  }

  /** Retry the last known selection after a failure. */
  retry(): void {
    this.generation += 1
    void this.pump()
  }

  private async pump(): Promise<void> {
    if (this.inFlight) {
      this.needsAnotherPass = true
      return
    }
    this.inFlight = true
    this.needsAnotherPass = false
    const gen = this.generation
    const ids = [...this.latestIds]
    this.callbacks.onStatus('saving', null)
    try {
      const payload = await this.saveFn(this.requestId, ids)
      if (gen !== this.generation) {
        // A newer selection was scheduled while this request was in flight.
      } else {
        const synced = dedupeLogoIds(payload.selected_optional_logo_ids ?? ids)
        this.latestIds = synced
        this.callbacks.onServerSyncedIds?.(synced)
        this.callbacks.onStatus('saved', null)
      }
    } catch (e) {
      if (gen === this.generation) {
        const message = e instanceof Error ? e.message : 'Could not save watermark logos'
        this.callbacks.onStatus('error', message)
      }
    } finally {
      this.inFlight = false
      if (this.needsAnotherPass || this.generation !== gen) {
        void this.pump()
      }
    }
  }
}
