/** Documentation request media fulfillment (mirrors backend summary shape). */

export type CoverageType = 'photo' | 'video'

export type FulfillmentLoadState = 'idle' | 'loading' | 'ready' | 'error'

export interface DocumentationFulfillment {
  requiredTypes: CoverageType[]
  fallbackAny: boolean
  presentTypes: CoverageType[]
  missingTypes: CoverageType[]
  eligibleCount: number
  complete: boolean
  message: string | null
}

const COVERAGE_NEEDED_RE = /coverage\s+needed\s*:\s*(.+)/i
const SPECIAL_INSTRUCTIONS_RE = /special\s+instructions?\s*:/i
const PHOTO_RE = /\bphotos?\b/i
const VIDEO_RE = /\bvideos?\b/i

/** Parse Photo/Video requirements from free-text; null => legacy any-media fallback. */
export function parseRequiredCoverage(requirements?: string | null): CoverageType[] | null {
  if (requirements == null) return null
  let text = String(requirements).trim()
  if (!text) return null

  const special = SPECIAL_INSTRUCTIONS_RE.exec(text)
  if (special?.index != null) {
    text = text.slice(0, special.index)
  }

  const match = COVERAGE_NEEDED_RE.exec(text)
  if (!match) return null

  const coveragePart = (match[1] ?? '').split(/\r?\n/)[0]?.trim() ?? ''
  if (!coveragePart) return null

  const needed: CoverageType[] = []
  if (PHOTO_RE.test(coveragePart)) needed.push('photo')
  if (VIDEO_RE.test(coveragePart)) needed.push('video')
  return needed.length > 0 ? needed : null
}

export function parseFulfillmentPayload(raw: unknown): DocumentationFulfillment | null {
  if (raw == null || typeof raw !== 'object') return null
  const row = raw as Record<string, unknown>
  const requiredTypes = normalizeTypeList(row.required_types ?? row.requiredTypes)
  const presentTypes = normalizeTypeList(row.present_types ?? row.presentTypes)
  const missingTypes = normalizeTypeList(row.missing_types ?? row.missingTypes)
  const fallbackAny = Boolean(row.fallback_any ?? row.fallbackAny)
  const eligibleCount = Number(row.eligible_count ?? row.eligibleCount ?? 0)
  const complete = Boolean(row.complete)
  const messageRaw = row.message
  const message =
    messageRaw == null || messageRaw === ''
      ? null
      : String(messageRaw)

  return {
    requiredTypes,
    fallbackAny,
    presentTypes,
    missingTypes,
    eligibleCount: Number.isFinite(eligibleCount) ? eligibleCount : 0,
    complete,
    message,
  }
}

function normalizeTypeList(raw: unknown): CoverageType[] {
  if (!Array.isArray(raw)) return []
  const out: CoverageType[] = []
  for (const item of raw) {
    const value = String(item ?? '')
      .trim()
      .toLowerCase()
    if (value === 'photo' || value === 'video') {
      if (!out.includes(value)) out.push(value)
    }
  }
  return out
}

/** Default hint when API message is absent. */
export function fulfillmentHint(fulfillment: DocumentationFulfillment | null): string | null {
  if (!fulfillment) return null
  if (fulfillment.complete) return null
  if (fulfillment.message) return fulfillment.message
  if (fulfillment.fallbackAny) {
    return 'At least one admin-approved event documentation file is required before the request can complete.'
  }
  const missing = fulfillment.missingTypes
  if (missing.includes('photo') && missing.includes('video')) {
    return 'Missing required photo and video submissions.'
  }
  if (missing.includes('photo')) return 'Missing required photo submission.'
  if (missing.includes('video')) return 'Missing required video submission.'
  return 'Required documentation submissions are incomplete.'
}

export interface DocumentationCompletion {
  eligible: boolean
  alreadyCompleted: boolean
  scheduleEnded: boolean
  mediaReady: boolean
  message: string | null
}

export function parseCompletionPayload(raw: unknown): DocumentationCompletion | null {
  if (raw == null || typeof raw !== 'object') return null
  const row = raw as Record<string, unknown>
  const messageRaw = row.message
  return {
    eligible: Boolean(row.eligible),
    alreadyCompleted: Boolean(row.already_completed ?? row.alreadyCompleted),
    scheduleEnded: Boolean(row.schedule_ended ?? row.scheduleEnded),
    mediaReady: Boolean(row.media_ready ?? row.mediaReady),
    message: messageRaw == null || messageRaw === '' ? null : String(messageRaw),
  }
}

/** True when an approved request can be marked complete by Admin. */
export function canMarkRequestCompleted(input: {
  displayStatus: string
  rawStatus: string
  fulfillment: DocumentationFulfillment | null
  fulfillmentState: FulfillmentLoadState
  completion?: DocumentationCompletion | null
}): boolean {
  if (input.displayStatus !== 'approved') return false
  if (input.rawStatus.trim().toLowerCase() === 'completed') return false
  if (input.fulfillmentState !== 'ready') return false
  if (!input.fulfillment) return false
  if (input.completion) return input.completion.eligible === true
  return false
}
