import { describe, expect, it } from 'vitest'
import type { AiDetectionRow, AiResultLabel, ExifMetadata } from '../api/media'
import {
  aiDetectionOutcomeLabel,
  aiDetectionOutcomeToQueueTier,
  aiReviewRiskTier,
  resolveAiDetectionOutcome,
  reviewStatusLabel,
  type AiDetectionOutcomeCategory,
} from './aiDetection'
import {
  detectorAiDetectionStatusDisplay,
  detectorAiDetectionSummaryLabel,
  detectorAiRiskBand,
} from './reviewScanPresentation'

function row(partial: {
  ai_label: AiResultLabel
  visual_risk_level?: string | null
  visual_ai_probability?: number
  admin_review_triggers?: string[]
  ai_probability?: number
  omitExif?: boolean
}): AiDetectionRow {
  const includeExif =
    !partial.omitExif &&
    (partial.visual_risk_level !== undefined ||
      partial.visual_ai_probability != null ||
      partial.admin_review_triggers != null)

  const exif: ExifMetadata | undefined = includeExif
    ? {
        has_exif: false,
        field_count: 0,
        fields: [],
        flags: [],
        visual_risk_level:
          partial.visual_risk_level === null
            ? undefined
            : partial.visual_risk_level,
        visual_ai_probability: partial.visual_ai_probability,
        admin_review_triggers: partial.admin_review_triggers,
      }
    : undefined

  return {
    id: 1,
    media_id: 1,
    media_name: 'sample.jpg',
    media_url: '',
    member_name: 'Tester',
    ai_result: partial.ai_label,
    ai_probability: partial.ai_probability ?? 0.1,
    confidence_score: 0.9,
    confidence_level: 'high',
    review_status: 'pending_review',
    reviewed_by_admin: false,
    ai_label: partial.ai_label,
    confidence_text: '',
    exif_metadata: exif,
  }
}

/** Same outcome string must appear on list, modal, advanced details, and dashboard badge. */
function assertSurfaceConsistency(r: AiDetectionRow, expected: AiDetectionOutcomeCategory) {
  const resolved = resolveAiDetectionOutcome(r)
  expect(resolved).toBe(expected)
  const label = aiDetectionOutcomeLabel(expected)
  expect(aiDetectionOutcomeLabel(resolved)).toBe(label)

  const summary = detectorAiDetectionSummaryLabel(r)
  expect(summary === label || summary.startsWith(`${label} (`)).toBe(true)

  expect(detectorAiDetectionStatusDisplay(r).label).toBe(label)

  // Dashboard recent-item badge uses the same outcome label (not donut-bucket text alone).
  expect(aiDetectionOutcomeLabel(resolveAiDetectionOutcome(r))).toBe(label)
}

describe('shared AI detection outcome resolver (Admin Media Integrity)', () => {
  it('ai_generated + visual low → Suspicious (conflict, not AI Detected)', () => {
    const r = row({ ai_label: 'ai_generated', visual_risk_level: 'low' })
    assertSurfaceConsistency(r, 'suspicious')
  })

  it('ai_generated + visual high → AI Detected', () => {
    const r = row({
      ai_label: 'ai_generated',
      visual_risk_level: 'high',
      visual_ai_probability: 0.81,
    })
    assertSurfaceConsistency(r, 'ai_detected')
    expect(detectorAiDetectionSummaryLabel(r)).toBe('AI Detected (81%)')
  })

  it('human + visual low → No AI Detected', () => {
    const r = row({
      ai_label: 'human',
      visual_risk_level: 'low',
      visual_ai_probability: 0.12,
    })
    assertSurfaceConsistency(r, 'no_ai_detected')
    expect(detectorAiDetectionSummaryLabel(r)).toBe('No AI Detected (12%)')
  })

  it('human + visual high → Suspicious (do not claim AI Detected)', () => {
    const r = row({ ai_label: 'human', visual_risk_level: 'high' })
    assertSurfaceConsistency(r, 'suspicious')
  })

  it('suspicious + visual high → Suspicious (never upgraded to AI Detected)', () => {
    const r = row({ ai_label: 'suspicious', visual_risk_level: 'high' })
    assertSurfaceConsistency(r, 'suspicious')
  })

  it('suspicious + visual low → Suspicious', () => {
    const r = row({ ai_label: 'suspicious', visual_risk_level: 'low' })
    assertSurfaceConsistency(r, 'suspicious')
  })

  it('pending + visual high → Pending Scan (visual ignored)', () => {
    const r = row({ ai_label: 'pending', visual_risk_level: 'high' })
    assertSurfaceConsistency(r, 'pending')
  })

  it('pending + detector unavailable → Requires Manual Review', () => {
    const r = row({
      ai_label: 'pending',
      admin_review_triggers: ['detector_unavailable'],
    })
    assertSurfaceConsistency(r, 'unavailable')
  })

  it('missing ai_label path (parsed pending) + visual high → Pending Scan', () => {
    // Empty/unknown API results become ai_label pending in parseAiDetectionRow.
    const r = row({ ai_label: 'pending', visual_risk_level: 'high' })
    assertSurfaceConsistency(r, 'pending')
  })

  it('missing AI and visual data on human → Requires Manual Review (not No AI Detected)', () => {
    const r = row({ ai_label: 'human', omitExif: true })
    assertSurfaceConsistency(r, 'unavailable')
  })

  it('conflicting detector signals (ai_generated + suspicious visual) → Suspicious', () => {
    const r = row({ ai_label: 'ai_generated', visual_risk_level: 'suspicious' })
    assertSurfaceConsistency(r, 'suspicious')
  })

  it('normal completed human result → No AI Detected', () => {
    const r = row({ ai_label: 'human', visual_risk_level: 'low' })
    assertSurfaceConsistency(r, 'no_ai_detected')
  })

  it('ai_generated with no visual metadata still → AI Detected (explicit label)', () => {
    const r = row({ ai_label: 'ai_generated', omitExif: true })
    assertSurfaceConsistency(r, 'ai_detected')
  })

  it('exposes stable user-facing labels', () => {
    expect(aiDetectionOutcomeLabel('ai_detected')).toBe('AI Detected')
    expect(aiDetectionOutcomeLabel('no_ai_detected')).toBe('No AI Detected')
    expect(aiDetectionOutcomeLabel('suspicious')).toBe('Suspicious')
    expect(aiDetectionOutcomeLabel('pending')).toBe('Pending Scan')
    expect(aiDetectionOutcomeLabel('unavailable')).toBe('Requires Manual Review')
  })

  it('maps queue donut buckets from the shared outcome (not a second classifier)', () => {
    expect(aiDetectionOutcomeToQueueTier('ai_detected')).toBe('high')
    expect(aiDetectionOutcomeToQueueTier('no_ai_detected')).toBe('low')
    expect(aiDetectionOutcomeToQueueTier('suspicious')).toBe('suspicious')
    expect(aiDetectionOutcomeToQueueTier('pending')).toBe('suspicious')
    expect(aiDetectionOutcomeToQueueTier('unavailable')).toBe('suspicious')
    expect(
      aiReviewRiskTier(row({ ai_label: 'human', visual_risk_level: 'high' })),
    ).toBe('suspicious')
    expect(
      aiReviewRiskTier(row({ ai_label: 'ai_generated', visual_risk_level: 'high' })),
    ).toBe('high')
  })

  it('renames auto-cleared review status display without changing stored value', () => {
    expect(reviewStatusLabel('automated_low_ai_risk')).toBe('No AI Detected (auto)')
  })

  it('keeps detector band probability thresholds unchanged', () => {
    expect(
      detectorAiRiskBand(row({ ai_label: 'human', visual_ai_probability: 0.45 })),
    ).toBe('HIGH')
    expect(
      detectorAiRiskBand(row({ ai_label: 'human', visual_ai_probability: 0.3 })),
    ).toBe('SUSPICIOUS')
    expect(
      detectorAiRiskBand(row({ ai_label: 'human', visual_ai_probability: 0.29 })),
    ).toBe('LOW')
  })
})
