import { describe, expect, it } from 'vitest'
import { extractIntegrityMemberName, formatAdminNotificationCopy } from './notificationDisplay'
import { parseNotification, routeForNotification } from './notifications'

describe('formatAdminNotificationCopy', () => {
  it('formats integrity alerts with member name first', () => {
    const copy = formatAdminNotificationCopy(
      'AI Risk Alert',
      'High AI-generation risk detected on "campus.jpg" by John Peter Codilla. Administrator review required.',
      { category: 'ai_detection', actionType: 'review_media', resolved: false },
    )
    expect(copy.title).toBe('John Peter Codilla: Media Integrity Alert')
    expect(copy.message).toBe('Media integrity review required for this uploaded media.')
  })

  it('uses resolved integrity description when read', () => {
    const copy = formatAdminNotificationCopy(
      'Source Verification Required',
      'Camera capture provenance could not be confirmed for "clip.mp4" by Shan Lee. Administrator verification required.',
      { category: 'ai_detection', actionType: 'review_media', resolved: true },
    )
    expect(copy.title).toBe('Shan Lee: Media Integrity Alert')
    expect(copy.message).toBe('Media integrity review completed.')
  })

  it('keeps integrity stored copy when member name is unavailable', () => {
    const copy = formatAdminNotificationCopy('AI Risk Alert', 'No uploader embedded here.', {
      category: 'ai_detection',
      actionType: 'review_media',
      resolved: false,
    })
    expect(copy.title).toBe('AI Risk Alert')
    expect(copy.message).toBe('No uploader embedded here.')
  })

  it('does not rewrite non-integrity categories with integrity wording', () => {
    const copy = formatAdminNotificationCopy(
      'Assignment declined',
      'Shan Lee declined the Photographer assignment for "Event".',
      { category: 'task_assignment', actionType: 'view_task' },
    )
    expect(copy.title).toBe('Shan Lee declined an assignment')
  })
})

describe('extractIntegrityMemberName', () => {
  it('parses uploaded-by and by-file patterns', () => {
    expect(
      extractIntegrityMemberName('Administrator verification is required. File "a.jpg" uploaded by Ana Cruz.'),
    ).toBe('Ana Cruz')
    expect(
      extractIntegrityMemberName('Suspicious indicators found on "a.jpg" by Dan Thee. Review recommended.'),
    ).toBe('Dan Thee')
  })
})

describe('formatAdminNotificationCopy assignments', () => {
  it('puts actor name first for declined assignments', () => {
    const copy = formatAdminNotificationCopy(
      'Assignment declined',
      'Shan Lee declined the Photographer assignment for "Non-faculty Seminar". Reason: Schedule conflict',
    )
    expect(copy.title).toBe('Shan Lee declined an assignment')
    expect(copy.message).toContain('Photographer assignment for "Non-faculty Seminar"')
    expect(copy.message).toContain('Reason: Schedule conflict')
    expect(copy.message.startsWith('Shan Lee')).toBe(false)
  })

  it('puts actor name first for media uploads', () => {
    const copy = formatAdminNotificationCopy(
      'New media uploaded',
      'Juan Dela Cruz uploaded "opening.jpg" for review.',
    )
    expect(copy.title).toBe('Juan Dela Cruz uploaded event documentation')
    expect(copy.message).toBe('File "opening.jpg" is ready for review.')
  })

  it('puts actor name first for accepted assignments', () => {
    const copy = formatAdminNotificationCopy(
      'Coverage confirmed',
      'Maria Santos accepted the Videographer role for "Campus Open Day".',
    )
    expect(copy.title).toBe('Maria Santos accepted an assignment')
    expect(copy.message).toBe('Videographer assignment for "Campus Open Day".')
  })

  it('keeps generic title when actor name is unavailable', () => {
    const copy = formatAdminNotificationCopy('Assignment declined', 'No actor embedded here.')
    expect(copy.title).toBe('Assignment declined')
    expect(copy.message).toBe('No actor embedded here.')
  })

  it('does not invent names for already actor-first titles', () => {
    const copy = formatAdminNotificationCopy(
      'Dan Thee declined an assignment',
      'Photographer assignment for "Seminar".',
    )
    expect(copy.title).toBe('Dan Thee declined an assignment')
    expect(copy.message).toBe('Photographer assignment for "Seminar".')
  })
})

describe('parseNotification display + navigation', () => {
  it('maps DATE RECEIVED timestamp without changing sort key', () => {
    const created = '2026-05-01T08:30:00.000Z'
    const n = parseNotification({
      id: 9,
      title: 'Assignment declined',
      message: 'Shan Lee declined the Photographer assignment for "Event". Reason: Busy',
      is_read: false,
      category: 'task_assignment',
      priority: 'high',
      action_type: 'view_task',
      action_ref_id: 44,
      created_at: created,
    })
    expect(n.title).toBe('Shan Lee declined an assignment')
    expect(n.createdAt?.toISOString()).toBe(created)
    expect(n.timeAgo.length).toBeGreaterThan(0)
    expect(n.route).toBe('/documentation-requests?assignment=44')
  })

  it('preserves integrity navigation for review alerts', () => {
    expect(routeForNotification('review_media', 'ai_detection', 12)).toBe(
      '/media-integrity?media=12',
    )
  })

  it('maps integrity inbox rows to name-first Media Integrity Alert titles', () => {
    const unread = parseNotification({
      id: 21,
      title: 'Suspicious Media: Review Required',
      message:
        'Suspicious indicators found on "shot.jpg" by John Peter Codilla. This is not a confirmed AI determination. Review recommended.',
      is_read: false,
      category: 'ai_detection',
      priority: 'high',
      action_type: 'review_media',
      action_ref_id: 12,
      created_at: '2026-05-01T08:30:00.000Z',
    })
    expect(unread.title).toBe('John Peter Codilla: Media Integrity Alert')
    expect(unread.message).toBe('Media integrity review required for this uploaded media.')
    expect(unread.route).toBe('/media-integrity?media=12')

    const resolved = parseNotification({
      id: 22,
      title: 'AI Risk Alert',
      message: 'High AI-generation risk detected on "shot.jpg" by John Peter Codilla. Administrator review required.',
      is_read: true,
      category: 'ai_detection',
      priority: 'high',
      action_type: 'review_media',
      action_ref_id: 12,
      created_at: '2026-05-01T08:30:00.000Z',
    })
    expect(resolved.title).toBe('John Peter Codilla: Media Integrity Alert')
    expect(resolved.message).toBe('Media integrity review completed.')
    expect(resolved.resolved).toBe(true)
  })
})
