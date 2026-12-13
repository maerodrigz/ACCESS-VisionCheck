import { describe, expect, it, vi } from 'vitest'
import {
  dedupeLogoIds,
  optionalLogosForPicker,
  RequestWatermarkLogoAutosave,
  toggleOptionalLogoSelection,
} from './requestWatermarkLogoAutosave'

describe('optional watermark logo selection helpers', () => {
  it('dedupes logo ids while preserving first-seen order', () => {
    expect(dedupeLogoIds([3, 1, 3, 2, 1])).toEqual([3, 1, 2])
  })

  it('toggles check and uncheck without duplicates', () => {
    expect(toggleOptionalLogoSelection([], 5)).toEqual([5])
    expect(toggleOptionalLogoSelection([5, 8], 5)).toEqual([8])
    expect(toggleOptionalLogoSelection([5, 8], 9)).toEqual([5, 8, 9])
    expect(toggleOptionalLogoSelection([5, 5], 5)).toEqual([])
  })

  it('keeps ACCESS out of the optional picker list', () => {
    const logos = [
      { slug: 'access', can_disable: false },
      { slug: 'ustp', can_disable: true },
      { slug: 'pafe', can_disable: true },
    ]
    expect(optionalLogosForPicker(logos).map((l) => l.slug)).toEqual(['ustp', 'pafe'])
  })
})

describe('RequestWatermarkLogoAutosave', () => {
  it('saves when a logo is checked', async () => {
    const saveFn = vi.fn(async (_id: number, logoIds: number[]) => ({
      selected_optional_logo_ids: logoIds,
    }))
    const statuses: string[] = []
    const synced: number[][] = []
    const autosave = new RequestWatermarkLogoAutosave(42, saveFn, {
      onStatus: (s) => statuses.push(s),
      onServerSyncedIds: (ids) => synced.push(ids),
    })

    autosave.schedule(toggleOptionalLogoSelection([], 7))
    await vi.waitFor(() => expect(saveFn).toHaveBeenCalled())
    expect(saveFn).toHaveBeenCalledWith(42, [7])
    expect(statuses).toContain('saving')
    expect(statuses.at(-1)).toBe('saved')
    expect(synced.at(-1)).toEqual([7])
  })

  it('saves when a logo is unchecked', async () => {
    const saveFn = vi.fn(async (_id: number, logoIds: number[]) => ({
      selected_optional_logo_ids: logoIds,
    }))
    const autosave = new RequestWatermarkLogoAutosave(42, saveFn, {
      onStatus: () => {},
    })
    autosave.schedule(toggleOptionalLogoSelection([7, 9], 7))
    await vi.waitFor(() => expect(saveFn).toHaveBeenCalledWith(42, [9]))
  })

  it('restores from GET-shaped payload ids (reopen)', () => {
    const persisted = [11, 12]
    // Simulates panel init: selected = payload.selected_optional_logo_ids
    expect(dedupeLogoIds(persisted)).toEqual([11, 12])
    expect(toggleOptionalLogoSelection(persisted, 11)).toEqual([12])
  })

  it('shows error status and keeps latest selection for retry', async () => {
    let fail = true
    const saveFn = vi.fn(async (_id: number, logoIds: number[]) => {
      if (fail) throw new Error('network down')
      return { selected_optional_logo_ids: logoIds }
    })
    const statuses: Array<{ status: string; err?: string | null }> = []
    const autosave = new RequestWatermarkLogoAutosave(42, saveFn, {
      onStatus: (status, errorMessage) => statuses.push({ status, err: errorMessage }),
    })

    autosave.schedule([3])
    await vi.waitFor(() => expect(statuses.some((s) => s.status === 'error')).toBe(true))
    expect(autosave.getLatestIds()).toEqual([3])
    expect(statuses.find((s) => s.status === 'error')?.err).toMatch(/network down/)

    fail = false
    autosave.retry()
    await vi.waitFor(() => expect(statuses.at(-1)?.status).toBe('saved'))
    expect(saveFn).toHaveBeenLastCalledWith(42, [3])
  })

  it('does not persist stale selections under rapid consecutive changes', async () => {
    const calls: number[][] = []
    let releaseFirst!: () => void
    const firstGate = new Promise<void>((resolve) => {
      releaseFirst = resolve
    })
    let call = 0
    const saveFn = vi.fn(async (_id: number, logoIds: number[]) => {
      call += 1
      calls.push([...logoIds])
      if (call === 1) await firstGate
      return { selected_optional_logo_ids: logoIds }
    })
    const synced: number[][] = []
    const autosave = new RequestWatermarkLogoAutosave(42, saveFn, {
      onStatus: () => {},
      onServerSyncedIds: (ids) => synced.push(ids),
    })

    autosave.schedule([1])
    await vi.waitFor(() => expect(saveFn).toHaveBeenCalledTimes(1))
    autosave.schedule([1, 2])
    autosave.schedule([1, 2, 3])
    releaseFirst()
    await vi.waitFor(() => expect(saveFn.mock.calls.length).toBeGreaterThanOrEqual(2))
    await vi.waitFor(() => expect(synced.at(-1)).toEqual([1, 2, 3]))
    // Final persisted payload must be the latest selection, not [1] alone after [1,2,3].
    expect(calls.at(-1)).toEqual([1, 2, 3])
    expect(synced.filter((ids) => ids.length === 1 && ids[0] === 1).length).toBeLessThanOrEqual(1)
  })

  it('never treats ACCESS as an optional toggle target in picker filtering', () => {
    const access = { slug: 'access', can_disable: false, id: 1 }
    const ustp = { slug: 'ustp', can_disable: true, id: 2 }
    expect(optionalLogosForPicker([access, ustp])).toEqual([ustp])
    // ACCESS id must not be introduced by toggle helpers used for optional logos.
    expect(toggleOptionalLogoSelection([], ustp.id)).toEqual([2])
  })
})
