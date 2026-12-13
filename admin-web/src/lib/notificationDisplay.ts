/**
 * Admin inbox alert title/description formatting.
 * Prefer actor-first titles; never invent actor names.
 */

export type NotificationDisplayCopy = {
  title: string
  message: string
}

const ACTOR_FIRST_TITLE =
  /^.+ (declined|accepted|completed) an assignment$/i
const ACTOR_UPLOAD_TITLE = /^.+ uploaded event documentation$/i
const ACTOR_SUBMIT_TITLE = /^.+ submitted a documentation request$/i
const ACTOR_RESUBMIT_TITLE = /^.+ resubmitted a documentation request$/i

function alreadyActorFirst(title: string): boolean {
  const t = title.trim()
  return (
    ACTOR_FIRST_TITLE.test(t) ||
    ACTOR_UPLOAD_TITLE.test(t) ||
    ACTOR_SUBMIT_TITLE.test(t) ||
    ACTOR_RESUBMIT_TITLE.test(t)
  )
}

/**
 * Rewrite historical generic titles using the actor name embedded in the message.
 * If the actor cannot be extracted, keep the original title/message.
 */
export function formatAdminNotificationCopy(
  title: string,
  message: string,
): NotificationDisplayCopy {
  const rawTitle = (title || 'Notification').trim()
  const rawMessage = (message || '').trim()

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
