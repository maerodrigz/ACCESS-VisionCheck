import { describe, expect, it } from 'vitest'
import {
  DOCUMENTATION_REQUEST_TZ,
  derivePriority,
  parseDate,
  parseDocumentationRequest,
} from './documentationRequests'

/** Fixed Asia/Manila afternoon so "today" is unambiguous across CI hosts. */
const MANILA_AFTERNOON_2026_12_11 = new Date('2026-12-11T06:00:00.000Z') // 14:00 Asia/Manila

function eventDay(isoDateOnly: string): Date {
  const parsed = parseDate(isoDateOnly)
  expect(parsed).toBeDefined()
  return parsed!
}

describe('parseDate date-only handling', () => {
  it('keeps YYYY-MM-DD as the intended calendar date (not UTC-shifted)', () => {
    const d = parseDate('2027-01-10')
    expect(d).toBeDefined()
    expect(d!.getFullYear()).toBe(2027)
    expect(d!.getMonth()).toBe(0)
    expect(d!.getDate()).toBe(10)
  })

  it('rejects invalid calendar dates', () => {
    expect(parseDate('2027-02-30')).toBeUndefined()
    expect(parseDate('not-a-date')).toBeUndefined()
    expect(parseDate('')).toBeUndefined()
    expect(parseDate(null)).toBeUndefined()
  })
})

describe('derivePriority calendar days (Asia/Manila)', () => {
  const now = MANILA_AFTERNOON_2026_12_11

  it('uses Asia/Manila as the operating timezone constant', () => {
    expect(DOCUMENTATION_REQUEST_TZ).toBe('Asia/Manila')
  })

  it('event today in Asia/Manila → urgent (not past/high from UTC parse)', () => {
    // Same civil day as `now` in Manila; afternoon local time previously flipped to high.
    expect(derivePriority(eventDay('2026-12-11'), 'pending', now)).toBe('urgent')
    expect(derivePriority(eventDay('2026-12-11'), 'approved', now)).toBe('urgent')
  })

  it('event tomorrow → urgent', () => {
    expect(derivePriority(eventDay('2026-12-12'), 'pending', now)).toBe('urgent')
  })

  it('event 2 calendar days away → urgent', () => {
    expect(derivePriority(eventDay('2026-12-13'), 'pending', now)).toBe('urgent')
  })

  it('event 3 days away → high', () => {
    expect(derivePriority(eventDay('2026-12-14'), 'pending', now)).toBe('high')
  })

  it('event 7 days away → high', () => {
    expect(derivePriority(eventDay('2026-12-18'), 'pending', now)).toBe('high')
  })

  it('event 8 days away → normal', () => {
    expect(derivePriority(eventDay('2026-12-19'), 'pending', now)).toBe('normal')
  })

  it('event 21 days away → normal', () => {
    expect(derivePriority(eventDay('2027-01-01'), 'pending', now)).toBe('normal')
  })

  it('event 22 days away → low', () => {
    expect(derivePriority(eventDay('2027-01-02'), 'pending', now)).toBe('low')
  })

  it('event 30 days away → low', () => {
    expect(derivePriority(eventDay('2027-01-10'), 'pending', now)).toBe('low')
  })

  it('past event with pending status → high', () => {
    expect(derivePriority(eventDay('2026-12-10'), 'pending', now)).toBe('high')
    expect(derivePriority(eventDay('2026-11-01'), 'approved', now)).toBe('high')
  })

  it('completed / archived / rejected → low', () => {
    expect(derivePriority(eventDay('2026-12-12'), 'completed', now)).toBe('low')
    expect(derivePriority(eventDay('2026-12-12'), 'archived', now)).toBe('low')
    expect(derivePriority(eventDay('2026-12-12'), 'rejected', now)).toBe('low')
  })

  it('missing or invalid event date → normal', () => {
    expect(derivePriority(undefined, 'pending', now)).toBe('normal')
    expect(derivePriority(new Date(Number.NaN), 'pending', now)).toBe('normal')
  })

  it('regression: date-only today is not classified past because of UTC midnight', () => {
    // Naive `new Date('2026-12-11')` is UTC midnight = Dec 10 evening in Manila-adjacent math
    // against a Manila afternoon `Date.now()`. Calendar-day path must stay urgent.
    const naiveUtc = new Date('2026-12-11')
    const safe = parseDate('2026-12-11')!
    expect(derivePriority(safe, 'pending', now)).toBe('urgent')
    // Document the old failure mode when a UTC-midnight Date is compared by ms floor:
    const legacyDays = Math.floor((naiveUtc.getTime() - now.getTime()) / 86_400_000)
    expect(legacyDays).toBeLessThan(0)
  })
})

describe('parseDocumentationRequest priority wiring', () => {
  it('maps date-only event_date through safe parse into calendar components', () => {
    const item = parseDocumentationRequest({
      request_id: 12,
      event_name: 'Far workshop',
      event_date: '2027-01-10',
      status: 'pending',
      requester_name: 'Org',
    })
    expect(item.eventDate?.getFullYear()).toBe(2027)
    expect(item.eventDate?.getMonth()).toBe(0)
    expect(item.eventDate?.getDate()).toBe(10)
    expect(item.displayStatus).toBe('pending')
    expect(item.priority).toBe(derivePriority(item.eventDate, item.displayStatus))
  })
})
