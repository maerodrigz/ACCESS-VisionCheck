import { describe, expect, it } from 'vitest'
import { formatAdminNotificationCopy } from './notificationDisplay'
import { parseNotification, routeForNotification } from './notifications'

describe('formatAdminNotificationCopy', () => {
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
})
