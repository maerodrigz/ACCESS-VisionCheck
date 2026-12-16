import { describe, expect, it } from 'vitest'
import {
  canMarkRequestCompleted,
  fulfillmentHint,
  parseCompletionPayload,
  parseFulfillmentPayload,
  parseRequiredCoverage,
} from './documentationFulfillment'

describe('parseRequiredCoverage', () => {
  it('parses photo only', () => {
    expect(parseRequiredCoverage('Coverage needed: Photo')).toEqual(['photo'])
  })

  it('parses video only', () => {
    expect(parseRequiredCoverage('Coverage needed: Video')).toEqual(['video'])
  })

  it('parses photo and video', () => {
    expect(parseRequiredCoverage('Coverage needed: Photo and Video')).toEqual([
      'photo',
      'video',
    ])
  })

  it('tolerates case and plural variations', () => {
    expect(parseRequiredCoverage('coverage needed: PHOTOS')).toEqual(['photo'])
    expect(parseRequiredCoverage('COVERAGE NEEDED: videos')).toEqual(['video'])
  })

  it('ignores special instructions for requirements', () => {
    expect(
      parseRequiredCoverage(
        'Coverage needed: Photo\nSpecial instructions: Also shoot Video if possible',
      ),
    ).toEqual(['photo'])
    expect(parseRequiredCoverage('Special instructions: Photo and Video')).toBeNull()
  })

  it('uses null for empty or unparseable legacy text (fallback any)', () => {
    expect(parseRequiredCoverage('')).toBeNull()
    expect(parseRequiredCoverage(null)).toBeNull()
    expect(parseRequiredCoverage('Please document the event')).toBeNull()
    expect(parseRequiredCoverage('Coverage needed:')).toBeNull()
  })
})

describe('canMarkRequestCompleted', () => {
  const fulfilled = {
    requiredTypes: ['photo' as const],
    fallbackAny: false,
    presentTypes: ['photo' as const],
    missingTypes: [] as ('photo' | 'video')[],
    eligibleCount: 1,
    complete: true,
    message: null,
  }

  const missingVideo = {
    requiredTypes: ['photo' as const, 'video' as const],
    fallbackAny: false,
    presentTypes: ['photo' as const],
    missingTypes: ['video' as const],
    eligibleCount: 1,
    complete: false,
    message: 'Missing required video submission.',
  }

  it('blocks completion when a required type is missing', () => {
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'Approved',
        fulfillment: missingVideo,
        fulfillmentState: 'ready',
        completion: {
          eligible: false,
          alreadyCompleted: false,
          scheduleEnded: true,
          mediaReady: false,
          message: 'Missing required video submission.',
        },
      }),
    ).toBe(false)
    expect(fulfillmentHint(missingVideo)).toBe('Missing required video submission.')
  })

  it('reports Admin completion readiness only when backend eligibility is true', () => {
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'Approved',
        fulfillment: { ...fulfilled },
        fulfillmentState: 'ready',
        completion: {
          eligible: true,
          alreadyCompleted: false,
          scheduleEnded: true,
          mediaReady: true,
          message: null,
        },
      }),
    ).toBe(true)
  })

  it('blocks upcoming events even when fulfillment is complete', () => {
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'approved',
        fulfillment: { ...fulfilled },
        fulfillmentState: 'ready',
        completion: {
          eligible: false,
          alreadyCompleted: false,
          scheduleEnded: false,
          mediaReady: true,
          message: 'The event scheduled date and end time have not passed yet.',
        },
      }),
    ).toBe(false)
  })

  it('is not ready while loading or on error', () => {
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'Approved',
        fulfillment: { ...fulfilled },
        fulfillmentState: 'loading',
        completion: {
          eligible: true,
          alreadyCompleted: false,
          scheduleEnded: true,
          mediaReady: true,
          message: null,
        },
      }),
    ).toBe(false)
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'Approved',
        fulfillment: null,
        fulfillmentState: 'error',
      }),
    ).toBe(false)
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'Approved',
        fulfillment: { ...fulfilled },
        fulfillmentState: 'error',
      }),
    ).toBe(false)
  })

  it('requires approved and not already completed', () => {
    expect(
      canMarkRequestCompleted({
        displayStatus: 'pending',
        rawStatus: 'Pending',
        fulfillment: { ...fulfilled },
        fulfillmentState: 'ready',
        completion: {
          eligible: true,
          alreadyCompleted: false,
          scheduleEnded: true,
          mediaReady: true,
          message: null,
        },
      }),
    ).toBe(false)
    expect(
      canMarkRequestCompleted({
        displayStatus: 'approved',
        rawStatus: 'Completed',
        fulfillment: { ...fulfilled },
        fulfillmentState: 'ready',
        completion: {
          eligible: false,
          alreadyCompleted: true,
          scheduleEnded: true,
          mediaReady: true,
          message: 'This request is already completed.',
        },
      }),
    ).toBe(false)
  })
})

describe('parseCompletionPayload', () => {
  it('maps snake_case API payload', () => {
    expect(
      parseCompletionPayload({
        eligible: true,
        already_completed: false,
        schedule_ended: true,
        media_ready: true,
        message: null,
      }),
    ).toEqual({
      eligible: true,
      alreadyCompleted: false,
      scheduleEnded: true,
      mediaReady: true,
      message: null,
    })
  })
})

describe('parseFulfillmentPayload', () => {
  it('maps snake_case API payload', () => {
    const parsed = parseFulfillmentPayload({
      required_types: ['photo', 'video'],
      fallback_any: false,
      present_types: ['photo'],
      missing_types: ['video'],
      eligible_count: 2,
      complete: false,
      message: 'Missing required video submission.',
    })
    expect(parsed).toEqual({
      requiredTypes: ['photo', 'video'],
      fallbackAny: false,
      presentTypes: ['photo'],
      missingTypes: ['video'],
      eligibleCount: 2,
      complete: false,
      message: 'Missing required video submission.',
    })
  })
})
