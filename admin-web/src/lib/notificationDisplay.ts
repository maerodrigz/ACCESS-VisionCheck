/**
 * Admin inbox alert title/description formatting.
 * Prefer actor-first titles; never invent actor names.
 */

export type NotificationDisplayCopy = {
  title: string
  message: string
}

export type NotificationDisplayContext = {
  category?: string | null
  actionType?: string | null
  /** When true, integrity alerts use the resolved description. */
  resolved?: boolean
}

const ACTOR_FIRST_TITLE =
  /^.+ (declined|accepted|completed) an assignment$/i
const ACTOR_UPLOAD_TITLE = /^.+ uploaded event documentation$/i
const ACTOR_COVERAGE_TITLE = /^.+ uploaded event coverage$/i
const ACTOR_SUBMIT_TITLE = /^.+ submitted a documentation request$/i
const ACTOR_RESUBMIT_TITLE = /^.+ resubmitted a documentation request$/i
const INTEGRITY_ACTOR_FIRST = /^.+: Media Integrity Alert$/i

function alreadyActorFirst(title: string): boolean {
  const t = title.trim()
  return (
    ACTOR_FIRST_TITLE.test(t) ||
    ACTOR_UPLOAD_TITLE.test(t) ||
    ACTOR_COVERAGE_TITLE.test(t) ||
    ACTOR_SUBMIT_TITLE.test(t) ||
    ACTOR_RESUBMIT_TITLE.test(t) ||
    INTEGRITY_ACTOR_FIRST.test(t)
  )
}

/** Extract uploader/member name from stored integrity admin messages. Never invent names. */
export function extractIntegrityMemberName(message: string): string | null {
  const raw = (message || '').trim()
  if (!raw) return null

  const uploadedBy = raw.match(/\buploaded by\s+(.+?)\.\s*$/i) || raw.match(/\buploaded by\s+(.+?)\./i)
  if (uploadedBy?.[1]) {
    const name = uploadedBy[1].trim()
    if (name && name.toLowerCase() !== 'member') return name
  }

  const byMatch = raw.match(/\bon\s+"[^"]*"\s+by\s+(.+?)\./i) || raw.match(/\bfor\s+"[^"]*"\s+by\s+(.+?)\./i)
  if (byMatch?.[1]) {
    const name = byMatch[1].trim()
    if (name && name.toLowerCase() !== 'member') return name
  }

  return null
}

function formatIntegrityCopy(
  message: string,
  resolved: boolean,
): NotificationDisplayCopy | null {
  const actor = extractIntegrityMemberName(message)
  if (!actor) return null
  // Colon separator (no em dash in admin-facing copy).
  return {
    title: `${actor}: Media Integrity Alert`,
    message: resolved
      ? 'Media integrity review completed.'
      : 'Media integrity review required for this uploaded media.',
  }
}

/**
 * Rewrite historical generic titles using the actor name embedded in the message.
 * If the actor cannot be extracted, keep the original title/message.
 */
export function formatAdminNotificationCopy(
  title: string,
  message: string,
  context: NotificationDisplayContext = {},
): NotificationDisplayCopy {
  const rawTitle = (title || 'Notification').trim()
  const rawMessage = (message || '').trim()

  const isIntegrity =
    (context.category || '').toLowerCase() === 'ai_detection' &&
    (context.actionType || '') === 'review_media'

  if (isIntegrity) {
    const integrity = formatIntegrityCopy(rawMessage, context.resolved === true)
    if (integrity) return integrity
    // Fallback when member name is unavailable: keep stored title/message.
    return { title: rawTitle, message: rawMessage }
  }

  if (alreadyActorFirst(rawTitle)) {
    return { title: rawTitle, message: rawMessage }
  }

  const declined = rawMessage.match(
    /^(.+?) declined the (.+?) assignment for "([^"]+)"\.(?:\s*Reason:\s*(.+))?$/i,
  )
  if (rawTitle === 'Assignment declined' && declined) {
    const [, name, role, event, reason] = declined
    const actor = (name || '').trim()
    if (!actor) return { title: rawTitle, message: rawMessage }
    let description = `${role} assignment for "${event}".`
    if ((reason || '').trim()) description += ` Reason: ${reason.trim()}`
    return { title: `${actor} declined an assignment`, message: description }
  }

  const completed = rawMessage.match(
    /^(.+?) completed the (.+?) assignment for "([^"]+)"\.$/i,
  )
  if (rawTitle === 'Assignment completed' && completed) {
    const [, name, role, event] = completed
    const actor = (name || '').trim()
    if (!actor) return { title: rawTitle, message: rawMessage }
    return {
      title: `${actor} completed an assignment`,
      message: `${role} assignment for "${event}".`,
    }
  }

  const accepted = rawMessage.match(
    /^(.+?) accepted the (.+?) role for "([^"]+)"\.$/i,
  )
  if (
    (rawTitle === 'Coverage confirmed' || rawTitle.toLowerCase().includes('accepted')) &&
    accepted
  ) {
    const [, name, role, event] = accepted
    const actor = (name || '').trim()
    if (!actor) return { title: rawTitle, message: rawMessage }
    return {
      title: `${actor} accepted an assignment`,
      message: `${role} assignment for "${event}".`,
    }
  }

  const uploaded = rawMessage.match(/^(.+?) uploaded "([^"]+)" for review\.$/i)
  if (rawTitle === 'New media uploaded' && uploaded) {
    const [, name, fileName] = uploaded
    const actor = (name || '').trim()
    if (!actor) return { title: rawTitle, message: rawMessage }
    return {
      title: `${actor} uploaded event documentation`,
      message: `File "${fileName}" is ready for review.`,
    }
  }

  const submitted = rawMessage.match(/^(.+?) submitted "([^"]+)" for review\.$/i)
  if (rawTitle === 'New documentation request' && submitted) {
    const [, name, requestTitle] = submitted
    const actor = (name || '').trim()
    if (!actor) return { title: rawTitle, message: rawMessage }
    return {
      title: `${actor} submitted a documentation request`,
      message: `"${requestTitle}" is waiting for review.`,
    }
  }

  return { title: rawTitle, message: rawMessage }
}
