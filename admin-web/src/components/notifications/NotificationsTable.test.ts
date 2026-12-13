import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

describe('NotificationsTable column heading', () => {
  it('uses Date Received instead of When', () => {
    const source = readFileSync(
      resolve(__dirname, 'NotificationsTable.tsx'),
      'utf8',
    )
    expect(source).toContain('Date Received')
    expect(source).not.toMatch(/>\s*When\s*</)
  })
})

describe('NotificationCenterPage inbox actions', () => {
  it('exposes Mark All as Read and Clear Read Notifications with confirmation', () => {
    const source = readFileSync(
      resolve(__dirname, '../../pages/NotificationCenterPage.tsx'),
      'utf8',
    )
    expect(source).toContain('Mark All as Read')
    expect(source).toContain('Clear Read Notifications')
    expect(source).toContain('AdminConfirmDialog')
    expect(source).toContain('clearReadNotifications')
    expect(source).toContain('markAllNotificationsRead')
    expect(source).toContain('prev.filter((n) => n.unread)')
  })
})
