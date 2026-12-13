import type { AiDetectionRow, ExifMetadata, ExifMetadataField, ReviewStatus } from '../api/media'
import {
  aiDetectionOutcomeColor,
  aiDetectionOutcomeLabel,
  resolveAiDetectionOutcome,
  reviewStatusLabel,
} from './aiDetection'

export type VisualRiskBand = 'LOW' | 'SUSPICIOUS' | 'HIGH'

export type CameraMetadataStatus = 'Present' | 'Partial' | 'Missing' | 'Unknown'

const MANUAL_REVIEW_STATUSES: ReviewStatus[] = ['pending_review', 'needs_further_review']

const REVIEW_TRIGGER_LABELS: Record<string, string> = {
  visual_high: 'Visual detector: AI Detected.',
  visual_suspicious: 'Visual detector: Suspicious / inconclusive AI signals.',
  detector_unavailable: 'Video AI detector did not finish; Requires Manual Review.',
  security_ai_metadata: 'AI-related metadata indicator in the file.',
  filename_reexport: 'Filename suggests a gallery save, download, or re-export.',
  provenance_absent: 'No reliable original camera or container provenance.',
  provenance_partial_android:
    'Partial Android recording metadata without camera make/model. This alone is not treated as AI Detected.',
  provenance_partial_other: 'Capture provenance is only partially verified.',
  provenance_download_resave: 'Photo appears to be a download or re-save without in-camera proof.',
  combined: 'Multiple integrity signals require an officer decision.',
}

export function integrityReviewTriggerLines(row: AiDetectionRow): string[] {
  const raw = row.exif_metadata?.admin_review_triggers
  if (!Array.isArray(raw) || raw.length === 0) return []
  const seen = new Set<string>()
  const out: string[] = []
  for (const code of raw) {
    const key = String(code).trim().toLowerCase()
    if (!key || key === 'combined' || seen.has(key)) continue
    seen.add(key)
    out.push(REVIEW_TRIGGER_LABELS[key] ?? key.replace(/_/g, ' '))
  }
  const driver = (row.exif_metadata?.primary_review_driver ?? '').trim().toLowerCase()
  if (driver && driver !== 'none' && REVIEW_TRIGGER_LABELS[driver] && !seen.has(driver)) {
    out.unshift(REVIEW_TRIGGER_LABELS[driver])
  }
  return out
}

/**
 * PROBE visual band from stored visual_risk_level (or legacy probability fallback).
 * Detector-only; not filename / provenance queue rules. Thresholds unchanged.
 */
export function detectorAiRiskBand(row: AiDetectionRow): VisualRiskBand {
  const level = String(row.exif_metadata?.visual_risk_level ?? '').toLowerCase()
  if (level === 'high') return 'HIGH'
  if (level === 'suspicious') return 'SUSPICIOUS'
  if (level === 'low') return 'LOW'
  const p = row.exif_metadata?.visual_ai_probability
  if (p != null && !Number.isNaN(p)) {
    if (p >= 0.45) return 'HIGH'
    if (p >= 0.3) return 'SUSPICIOUS'
    return 'LOW'
  }
  return 'LOW'
}

/** @deprecated Prefer detectorAiRiskBand for assessment UI. */
export function visualAiRiskBand(row: AiDetectionRow): VisualRiskBand {
  return detectorAiRiskBand(row)
}

export function visualAiRiskColor(band: VisualRiskBand): string {
  if (band === 'HIGH') return 'var(--color-danger)'
  if (band === 'SUSPICIOUS') return 'var(--color-warning)'
  return 'var(--color-success)'
}

/** Synthetic-media AI score (0–100%) from PROBE/WaveRep metadata or stored ai_probability. */
export function probeRawPFakePercent(row: AiDetectionRow): string | null {
  const probe = row.exif_metadata?.visual_ai_probability
  if (probe != null && !Number.isNaN(probe)) {
    return `${Math.round(Math.min(1, Math.max(0, probe)) * 100)}%`
  }
  const stored = row.ai_probability
  if (stored != null && !Number.isNaN(stored)) {
    return `${Math.round(Math.min(1, Math.max(0, stored)) * 100)}%`
  }
  return null
}

/** Plain label for Scan Results (photo/video practice integrity). */
export function detectorAiScoreLabel(row: AiDetectionRow): string | null {
  const pct = probeRawPFakePercent(row)
  return pct != null ? `AI score: ${pct}` : null
}

/**
 * Main Scan Results label from the shared resolver, e.g. "No AI Detected (12%)".
 * Score percent is informational only; it does not change the outcome category.
 */
export function detectorAiDetectionSummaryLabel(row: AiDetectionRow): string {
  const outcome = resolveAiDetectionOutcome(row)
  const label = aiDetectionOutcomeLabel(outcome)
  if (outcome === 'pending' || outcome === 'unavailable') return label
  const pct = probeRawPFakePercent(row)
  return pct ? `${label} (${pct})` : label
}

/** @deprecated Prefer detectorAiDetectionSummaryLabel. */
export function detectorAiRiskSummaryLabel(row: AiDetectionRow): string {
  return detectorAiDetectionSummaryLabel(row)
}

/** @deprecated Prefer detectorAiDetectionSummaryLabel. */
export function visualAiRiskSummaryLabel(row: AiDetectionRow): string {
  return detectorAiDetectionSummaryLabel(row)
}

/** Detection Status line for advanced details — same resolver as list/modal/dashboard. */
export function detectorAiDetectionStatusDisplay(row: AiDetectionRow): {
  label: string
  color: string
} {
  const outcome = resolveAiDetectionOutcome(row)
  return {
    label: aiDetectionOutcomeLabel(outcome),
    color: aiDetectionOutcomeColor(outcome),
  }
}

export interface SourceVerificationDisplay {
  status: 'Verified' | 'Partially verified' | 'Requires review' | 'Unknown'
  detail: string
  color: string
}

/** Source / provenance verification — separate from automated AI detection result. */
export function sourceVerificationDisplay(row: AiDetectionRow): SourceVerificationDisplay {
  const outcome = (row.exif_metadata?.provenance_policy_outcome ?? '').trim().toLowerCase()
  const cam = cameraMetadataStatus(row.exif_metadata)

  if (outcome === 'source_unverified') {
    return {
      status: 'Requires review',
      detail: 'File source could not be verified from metadata.',
      color: 'var(--color-warning)',
    }
  }
  if (outcome === 'source_partially_verified' || cam === 'Partial') {
    return {
      status: 'Partially verified',
      detail: 'Some device or container metadata is present, but not full in-camera proof.',
      color: 'var(--color-warning)',
    }
  }
  if (outcome === 'low_ai_risk' || cam === 'Present') {
    return {
      status: 'Verified',
      detail: 'Provenance checks passed under current policy (does not prove image authenticity).',
      color: 'var(--color-success)',
    }
  }
  if (cam === 'Missing') {
    return {
      status: 'Requires review',
      detail: 'Camera-identifying metadata is missing or incomplete.',
      color: 'var(--color-warning)',
    }
  }
  return {
    status: 'Unknown',
    detail: 'Limited provenance data for this file.',
    color: 'var(--color-text-secondary)',
  }
}

export interface AdminDecisionDisplay {
  label: string
  pending: boolean
  color: string
}

/** Admin workflow state from backend review_status (display only). */
export function adminDecisionDisplay(status: ReviewStatus): AdminDecisionDisplay {
  switch (status) {
    case 'pending_review':
    case 'needs_further_review':
      return { label: 'Pending', pending: true, color: 'var(--color-warning)' }
    case 'verified_human':
    case 'accepted_with_warning':
      return { label: 'Verified (human)', pending: false, color: 'var(--color-success)' }
    case 'confirmed_ai_generated':
    case 'verified_ai_generated':
      return { label: 'Confirmed AI / manipulated', pending: false, color: 'var(--color-danger)' }
    case 'reupload_requested':
      return { label: 'Re-upload requested', pending: false, color: 'var(--color-accent-blue)' }
    case 'rejected':
      return { label: 'Rejected', pending: false, color: 'var(--color-danger)' }
    case 'automated_low_ai_risk':
      return { label: 'Auto-cleared', pending: false, color: 'var(--color-success)' }
    default:
      return { label: reviewStatusLabel(status), pending: false, color: 'var(--color-text-secondary)' }
  }
}

/** Collapse EXIF padding and non-breaking spaces for readable admin copy (display only). */
export function normalizeScanDisplayText(raw: string): string {
  return raw
    .replace(/\u00a0/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function fieldHasValue(value: string): boolean {
  const v = normalizeScanDisplayText(value)
  return v.length > 0 && v !== '—' && v !== '-' && v.toLowerCase() !== 'n/a'
}

function findFieldValue(fields: ExifMetadataField[], keys: string[], labelIncludes: string[] = []): string | undefined {
  for (const f of fields) {
    const key = f.key.toLowerCase()
    const label = f.label.toLowerCase()
    const keyMatch = keys.some((k) => key === k.toLowerCase() || key.endsWith(`:${k.toLowerCase()}`))
    const labelMatch = labelIncludes.some((part) => label.includes(part.toLowerCase()))
    if (!keyMatch && !labelMatch) continue
    if (!fieldHasValue(f.value)) continue
    return normalizeScanDisplayText(f.value)
  }
  return undefined
}

function isVideoContainerMeta(meta: ExifMetadata): boolean {
  return meta.is_video === true || meta.format === 'video_container'
}

/** Camera-identifying metadata (photo EXIF or video container), display only. */
export function cameraMetadataStatus(meta?: ExifMetadata): CameraMetadataStatus {
  if (!meta) return 'Unknown'
  const strength = (meta.camera_provenance_strength ?? '').toLowerCase()
  if (strength === 'strong') return 'Present'
  if (strength === 'partial') return 'Partial'
  if (strength === 'absent') return 'Missing'
  const fields = meta.fields ?? []
  const make = findFieldValue(fields, ['Make', 'make'], ['camera make', 'manufacturer'])
  const model = findFieldValue(fields, ['Model', 'model'], ['camera model'])
  if (make && model) return 'Present'
  if (make || model) return 'Partial'
  if (!meta.has_exif || fields.length === 0) return 'Missing'
  if (isVideoContainerMeta(meta) && fields.length > 0) return 'Partial'
  return 'Unknown'
}

export interface CameraFileDisplayRow {
  label: string
  value: string
}

const EXIF_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'] as const

function formatCaptureParts(year: string, month: number, day: number, hour24: number, minute: string): string {
  const monthIdx = Math.max(0, Math.min(11, month - 1))
  const ampm = hour24 >= 12 ? 'PM' : 'AM'
  const hour12 = hour24 % 12 || 12
  return `${EXIF_MONTHS[monthIdx]} ${day}, ${year} · ${hour12}:${minute} ${ampm}`
}

/** Format EXIF or ISO container datetime strings for display without timezone conversion. */
export function formatExifCaptureDate(raw: string): string {
  const text = normalizeScanDisplayText(raw)
  const exif = text.match(/^(\d{4}):(\d{2}):(\d{2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?/)
  if (exif) {
    return formatCaptureParts(exif[1], parseInt(exif[2], 10), parseInt(exif[3], 10), parseInt(exif[4], 10), exif[5])
  }
  const iso = text.match(/^(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})/)
  if (iso) {
    return formatCaptureParts(iso[1], parseInt(iso[2], 10), parseInt(iso[3], 10), parseInt(iso[4], 10), iso[5])
  }
  return text
}

function formatFileFormatLabel(meta: ExifMetadata): string | undefined {
  const format = meta.format ? normalizeScanDisplayText(meta.format) : ''
  if (!format || !fieldHasValue(format)) return undefined
  if (format === 'video_container') return 'Video container (MP4/MOV metadata)'
  return format
}

function capitalizeWord(raw: string): string {
  const t = raw.trim()
  if (!t) return t
  return t.charAt(0).toUpperCase() + t.slice(1).toLowerCase()
}

function parsePixelDimension(raw?: string): number | null {
  if (!raw) return null
  const match = normalizeScanDisplayText(raw).match(/(\d{2,5})/)
  if (!match) return null
  const n = parseInt(match[1], 10)
  return Number.isFinite(n) && n > 0 ? n : null
}

function formatImageResolution(widthRaw?: string, heightRaw?: string): string | null {
  const w = parsePixelDimension(widthRaw)
  const h = parsePixelDimension(heightRaw)
  if (w != null && h != null) return `${w} × ${h} px`
  if (w != null) return `Width: ${w} px`
  if (h != null) return `Height: ${h} px`
  return null
}

/** Admin-friendly camera and file fields extracted from stored EXIF (display only). */
export function cameraFileDisplayRows(meta?: ExifMetadata): CameraFileDisplayRow[] {
  if (!meta) return []

  const fields = meta.fields ?? []
  const rows: CameraFileDisplayRow[] = []
  const videoContainer = isVideoContainerMeta(meta)

  const make = findFieldValue(
    fields,
    ['Make', 'make', 'com.android.manufacturer'],
    ['camera make', 'manufacturer'],
  )
  const model = findFieldValue(fields, ['Model', 'model', 'com.android.model'], ['camera model'])
  const captureRaw = findFieldValue(
    fields,
    [
      'DateTimeOriginal',
      'DateTime',
      'DateTimeDigitized',
      'creation_time',
      'com.apple.quicktime.creationdate',
    ],
    ['date taken', 'file date', 'digitized', 'capture', 'creation'],
  )
  const software = findFieldValue(fields, ['Software'], ['software'])
  const handler = findFieldValue(fields, ['handler_name', 'encoder'], ['handler', 'encoder'])
  const widthRaw = findFieldValue(
    fields,
    ['ImageWidth', 'ExifImageWidth', 'PixelXDimension'],
    ['width', 'image width'],
  )
  const heightRaw = findFieldValue(
    fields,
    ['ImageHeight', 'ExifImageHeight', 'PixelYDimension', 'ImageLength'],
    ['height', 'image height', 'image length'],
  )

  const strength = (meta.camera_provenance_strength ?? '').trim().toLowerCase()
  if (strength) {
    let provLabel = capitalizeWord(strength)
    if (strength === 'partial' && (make || model)) {
      provLabel = 'Partial (device tags in file; not full in-camera proof)'
    } else if (strength === 'strong') {
      provLabel = 'Strong (coherent in-camera metadata)'
    }
    rows.push({ label: 'Camera provenance', value: provLabel })
  }

  if (make) rows.push({ label: videoContainer ? 'Device make' : 'Camera Make', value: make })
  if (model) rows.push({ label: videoContainer ? 'Device model' : 'Camera Model', value: model })
  if (captureRaw) {
    rows.push({
      label: videoContainer ? 'Container creation time' : 'Capture Date',
      value: formatExifCaptureDate(captureRaw),
    })
  }
  const resolution = formatImageResolution(widthRaw, heightRaw)
  if (resolution) rows.push({ label: 'Image Resolution', value: resolution })

  const formatLabel = formatFileFormatLabel(meta)
  if (formatLabel) rows.push({ label: 'File Format', value: formatLabel })
  if (software) rows.push({ label: 'Camera Software', value: software })
  if (handler && videoContainer) rows.push({ label: 'Container encoder', value: handler })

  return rows
}

export function integrityNeedsAdminAction(row: AiDetectionRow): boolean {
  return MANUAL_REVIEW_STATUSES.includes(row.review_status)
}

/** Row label: manual queue vs automated provenance context (avoids "Review Reason" on auto-cleared scans). */
export function integrityContextRowLabel(row: AiDetectionRow): string {
  if (integrityNeedsAdminAction(row)) return 'Review reason'
  return 'Provenance notes'
}

function rawProvenanceReasons(row: AiDetectionRow): string[] {
  return (
    row.exif_metadata?.camera_provenance_reasons
      ?.map((r) => normalizeScanDisplayText(r))
      .filter((r) => r.length > 0) ?? []
  )
}

/** Turn backend provenance strings into short admin-readable lines. */
function humanizeProvenanceReason(raw: string): { kind: 'trigger' | 'fact'; text: string } {
  const lower = raw.toLowerCase()
  if (lower.includes('filename suggests') && (lower.includes('gallery') || lower.includes('download'))) {
    return {
      kind: 'trigger',
      text: 'The file name looks like a gallery save or download, not a direct from-camera name.',
    }
  }
  if (lower.includes('filename suggests') && lower.includes('re-export')) {
    return {
      kind: 'trigger',
      text: 'The file name looks like a re-export or saved copy, not an original camera filename.',
    }
  }
  if (lower.includes('admin review required')) {
    return { kind: 'trigger', text: 'Integrity policy requires an officer to confirm this upload.' }
  }
  const makeModel = raw.match(/camera make\/model present\s*\(([^)]+)\)/i)
  if (makeModel) {
    return { kind: 'fact', text: `Device recorded in metadata: ${makeModel[1].trim()}.` }
  }
  if (lower.includes('partial camera tag')) {
    const tag = raw.replace(/^partial camera tag:\s*/i, '').trim()
    return { kind: 'fact', text: tag ? `Partial device tag: ${tag}.` : 'Partial device tag in metadata.' }
  }
  if (lower.includes('capture timestamp present')) {
    return { kind: 'fact', text: 'Capture date and time are stored in the file metadata.' }
  }
  if (lower.includes('lens metadata')) {
    return { kind: 'fact', text: 'Lens information is present in metadata.' }
  }
  if (lower.includes('software tag present') || lower.includes('device/camera software')) {
    return { kind: 'fact', text: 'Camera or device software is listed in metadata.' }
  }
  if (lower.includes('no exif') || lower.includes('without camera exif')) {
    return { kind: 'fact', text: 'No usable camera EXIF was found in this file.' }
  }
  if (lower.includes('container') && lower.includes('device')) {
    return { kind: 'fact', text: raw.replace(/; admin review required\.?$/i, '').trim() }
  }
  const cleaned = raw.replace(/; admin review required\.?$/i, '').trim()
  return { kind: 'fact', text: cleaned }
}

/** One concise paragraph: why manual review is required (detector vs source separated). */
export function integrityManualReviewParagraph(row: AiDetectionRow): string | null {
  if (!integrityNeedsAdminAction(row)) return null

  const provenanceOutcome = (row.exif_metadata?.provenance_policy_outcome ?? '')
    .trim()
    .toLowerCase()
  const detectionOutcome = resolveAiDetectionOutcome(row)
  const pct = probeRawPFakePercent(row)
  const parsed = rawProvenanceReasons(row).map(humanizeProvenanceReason)
  const trigger = parsed.find((p) => p.kind === 'trigger')

  const sentences: string[] = []

  {
    const outcomeLabel = aiDetectionOutcomeLabel(detectionOutcome)
    if (detectionOutcome === 'ai_detected' || detectionOutcome === 'suspicious') {
      sentences.push(
        `${detectorDisplayName(row)} result: ${outcomeLabel}${pct ? ` (${pct} P(fake))` : ''}.`,
      )
    } else if (detectionOutcome === 'no_ai_detected' && pct) {
      sentences.push(`Detector result: No AI Detected (${pct} P(fake)).`)
    } else if (detectionOutcome === 'unavailable') {
      sentences.push('AI detection is unavailable or incomplete and Requires Manual Review.')
    }
  }

  const driver = (row.exif_metadata?.primary_review_driver ?? '').trim().toLowerCase()
  if (driver === 'provenance_partial_android' && detectionOutcome === 'no_ai_detected') {
    sentences.push(
      'Detector result is No AI Detected. Review is required because Android container metadata lacks camera make/model, not because the file was classified as AI Detected.',
    )
  } else if (trigger) {
    sentences.push(trigger.text)
  } else if (provenanceOutcome === 'source_unverified') {
    sentences.push('File source could not be verified from metadata alone.')
  } else if (provenanceOutcome === 'source_partially_verified') {
    if (detectionOutcome === 'no_ai_detected') {
      sentences.push(
        'File source is only partially verified. Manual review is driven by provenance policy, not by an AI Detected result.',
      )
    } else {
      sentences.push('File source is only partially verified and needs an officer decision.')
    }
  } else if (provenanceOutcome === 'elevated_ai_risk' || provenanceOutcome === 'high_ai_risk') {
    sentences.push('Integrity policy requires admin review for this detection and provenance mix.')
  } else if (sentences.length === 0) {
    sentences.push('This upload is in the manual review queue under the current integrity policy.')
  }

  if (detectionOutcome === 'no_ai_detected' && pct && sentences.length === 1 && !trigger) {
    sentences.push('Manual review is driven by source verification, not by the AI detection score.')
  }

  return sentences.join(' ')
}

/** @deprecated Use integrityManualReviewParagraph */
export function integrityManualReviewExplain(row: AiDetectionRow): {
  headline: string
  bullets: string[]
  nextStep: string
} | null {
  const paragraph = integrityManualReviewParagraph(row)
  if (!paragraph) return null
  return { headline: paragraph, bullets: [], nextStep: '' }
}

/** Bullet list for auto-cleared scans (audit notes only). */
export function integrityProvenanceBullets(row: AiDetectionRow): string[] {
  if (integrityNeedsAdminAction(row)) return []
  const seen = new Set<string>()
  const out: string[] = []
  for (const raw of rawProvenanceReasons(row)) {
    const { text } = humanizeProvenanceReason(raw)
    if (seen.has(text)) continue
    seen.add(text)
    out.push(text)
  }
  return out
}

/** @deprecated Use integrityProvenanceBullets */
export function integrityProvenanceNotes(row: AiDetectionRow): string | null {
  const bullets = integrityProvenanceBullets(row)
  return bullets.length > 0 ? bullets.join(' ') : null
}

/** @deprecated Use integrityManualReviewExplain */
export function integrityManualReviewReason(row: AiDetectionRow): string | null {
  const explain = integrityManualReviewExplain(row)
  if (!explain) return null
  return [explain.headline, ...explain.bullets].join(' ')
}

/** @deprecated Use integrityProvenanceNotes or integrityManualReviewReason */
export function integrityReviewReason(row: AiDetectionRow): string | null {
  if (integrityNeedsAdminAction(row)) return integrityManualReviewReason(row)
  return integrityProvenanceNotes(row)
}

/** Plain-language AI content check (main Review Scan view). */
export function aiContentCheckExplanation(row: AiDetectionRow): string {
  const outcome = resolveAiDetectionOutcome(row)
  const pct = probeRawPFakePercent(row)
  const pctPhrase = pct ? ` (${pct} estimated)` : ''
  switch (outcome) {
    case 'ai_detected':
      return `Automated screening classified this file as AI Detected${pctPhrase}. This is a detection result, not definitive proof.`
    case 'suspicious':
      return `Automated screening returned Suspicious, conflicting, or inconclusive signals${pctPhrase}. Requires Manual Review before deciding.`
    case 'no_ai_detected':
      return `Automated screening result: No AI Detected${pctPhrase}. This does not prove the file is authentic.`
    case 'pending':
      return 'AI detection is still pending. Results will appear when the scan completes.'
    case 'unavailable':
      return 'AI detection is unavailable or incomplete. Requires Manual Review.'
  }
}

/** Plain-language media source check (main Review Scan view). */
export function mediaSourceCheckExplanation(row: AiDetectionRow): string {
  return sourceVerificationDisplay(row).detail
}

/** Whether the current review status reflects policy automation vs admin action. */
export function reviewDecisionExplanation(row: AiDetectionRow): string {
  const pending = adminDecisionDisplay(row.review_status).pending
  if (row.review_status === 'automated_low_ai_risk') {
    return 'Set automatically under integrity policy. No administrator decision is recorded unless you override below.'
  }
  if (pending) {
    return 'No final administrator decision yet. Choose an action under Review Actions when you are ready.'
  }
  return 'Recorded from a prior administrator review or action. Automated screening informed the queue but does not replace your judgment.'
}

/** Short "Why this result?" from existing assessment data only. */
export function whyThisResultExplanation(row: AiDetectionRow): string {
  const manual = integrityManualReviewParagraph(row)
  if (manual) return manual
  const bullets = integrityProvenanceBullets(row)
  if (bullets.length > 0) return bullets.join(' ')
  if (row.review_status === 'automated_low_ai_risk') {
    return 'This upload met auto-clear rules under current policy: No AI Detected and acceptable source checks.'
  }
  return 'Use scan results, source verification, and the media preview together. Open Advanced Details for metadata and diagnostics.'
}

/** @deprecated Main view uses section explanations; kept for compatibility. */
export function integrityAssessmentSummary(row: AiDetectionRow): string {
  const detection = detectorAiDetectionSummaryLabel(row)
  const source = sourceVerificationDisplay(row).status
  const decision = adminDecisionDisplay(row.review_status).label
  if (integrityNeedsAdminAction(row)) {
    return `AI detection: ${detection}. Source: ${source}. Review decision pending (${decision}).`
  }
  if (row.review_status === 'automated_low_ai_risk') {
    return `AI detection: ${detection}. Source: ${source}. Auto-cleared by policy; override only if you disagree.`
  }
  return `AI detection: ${detection}. Source: ${source}. Review decision: ${decision}.`
}

/** Remaining EXIF fields not already shown in cameraFileDisplayRows (display only). */
export function supplementalExifFieldRows(meta?: ExifMetadata): CameraFileDisplayRow[] {
  if (!meta?.fields?.length) return []
  const shown = new Set(
    cameraFileDisplayRows(meta).map((r) => r.label.toLowerCase()),
  )
  const out: CameraFileDisplayRow[] = []
  const seen = new Set<string>()
  for (const f of meta.fields) {
    const label = normalizeScanDisplayText(f.label || f.key)
    const value = normalizeScanDisplayText(f.value)
    if (!fieldHasValue(value)) continue
    const key = `${label}:${value}`
    if (seen.has(key)) continue
    seen.add(key)
    if (shown.has(label.toLowerCase())) continue
    out.push({ label, value })
  }
  return out
}

export const PROBE_DETECTOR_DISPLAY_NAME = 'PROBE-DINOv2'

export const WAVEREP_DETECTOR_DISPLAY_NAME = 'WaveRep G4'

/** Display name from stored exif_metadata.detector_backend (never guess WaveRep for legacy rows). */
export function detectorDisplayName(row: AiDetectionRow): string {
  const raw = (row.exif_metadata?.detector_backend ?? '').trim().toLowerCase()
  if (raw === 'waverep_g4' || raw.startsWith('waverep')) return WAVEREP_DETECTOR_DISPLAY_NAME
  if (raw === 'probe' || raw.includes('probe')) return PROBE_DETECTOR_DISPLAY_NAME
  // Historical UnivFD rows remain readable; detector is retired from production.
  if (raw === 'univfd' || raw.includes('univfd')) return 'UnivFD (historical)'
  if (raw) return raw.replace(/_/g, ' ')
  return PROBE_DETECTOR_DISPLAY_NAME
}

export function detectorRiskHint(row: AiDetectionRow): string {
  const name = detectorDisplayName(row)
  return `${name} automated screening (not filename rules).`
}

export const INTEGRITY_AI_DISCLAIMER =
  'AI detection provides a screening result, not definitive proof that media is authentic or AI-generated.'