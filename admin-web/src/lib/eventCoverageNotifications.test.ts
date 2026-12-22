import { describe, expect, it } from 'vitest'
import { eventCoverageGalleryUrl } from './adminCrossLinks'
import type { MediaAsset } from './mediaLibrary'
import {
  albumKey,
  buildAlbums,
  galleryAlbumForRequest,
  galleryCoverageForRequest,
} from './mediaLibrary'
import { formatAdminNotificationCopy } from './notificationDisplay'
import { matchesNotificationFilter, parseNotification, routeForNotification } from './notifications'

function asset(
  partial: Partial<MediaAsset> & Pick<MediaAsset, 'id' | 'fileName' | 'isVideo'>,
): MediaAsset {
  const isVideo = partial.isVideo
  return {
    fileType: isVideo ? 'video' : 'image',
    fileUrl: `https://example.test/${partial.fileName}`,
    originalFileUrl: null,
    watermarkStatus: null,
    eventName: 'Campus Fair',
    albumName: 'Campus Fair',
    uploaderName: 'Maria Santos',
    uploadedBy: 4,
    uploadedAt: new Date('2026-12-17T00:00:00Z'),
    requestId: 42,
    mediaCategory: 'event_documentation',
    approvalStatus: 'pending',
    approvalRejectionReason: null,
    facebookPublishStatus: 'not_published',
    facebookPostId: null,
    facebookPublishedAt: null,
    eventDate: '2026-12-17',
    eventDescription: null,
    isBestShot: false,
    isPhoto: !isVideo,
    thumbnailUrl: `https://example.test/${partial.fileName}`,
    originalStreamUrl: null,
    mediaTypeLabel: isVideo ? 'Video' : 'Photo',
    uploaderRoleLabel: 'Member',
    publishedStatusLabel: 'Not published',
    approvalStatusLabel: 'Pending',
    formatLabel: isVideo ? 'Video' : 'Photo',
    estimatedFileSize: '1 MB',
    resolutionLabel: 'N/A',
    uploadDateLabel: 'Dec 17, 2026',
    isPublished: false,
    ...partial,
  }
}

describe('admin coverage upload notification navigation', () => {
  it('opens the Media Gallery for the notification event', () => {
    expect(routeForNotification('view_gallery', 'media_evaluation', 42)).toBe('/media?request=42')
    expect(eventCoverageGalleryUrl(42)).toBe('/media?request=42')
  })

  it('falls back to the Media Gallery when the event id is missing', () => {
    expect(routeForNotification('view_gallery', 'media_evaluation', null)).toBe('/media')
  })

  it('keeps integrity alerts on Media Integrity', () => {
    expect(routeForNotification('review_media', 'ai_detection', 12)).toBe(
      '/media-integrity?media=12',
    )
    expect(routeForNotification('review_media', 'media_evaluation', 22)).toBe(
      '/media-integrity?media=22',
    )
  })

  it('keeps coverage upload copy actor-first and shows it under Media', () => {
    const copy = formatAdminNotificationCopy(
      'Maria Santos uploaded event coverage',
      'New event coverage upload for "Campus Fair". Photos uploaded on 17 Dec 2026, 7:54 AM PHT.',
      { category: 'media_evaluation', actionType: 'view_gallery' },
    )
    expect(copy.title).toBe('Maria Santos uploaded event coverage')
    expect(copy.message).toContain('Campus Fair')

    const parsed = parseNotification({
      id: 8,
      title: 'Maria Santos uploaded event coverage',
      message: 'New event coverage upload for "Campus Fair". Photos uploaded on 17 Dec 2026, 7:54 AM PHT.',
      is_read: false,
      category: 'media_evaluation',
      action_type: 'view_gallery',
      action_ref_id: 42,
      created_at: '2026-12-17T00:00:00.000Z',
    })
    expect(parsed.unread).toBe(true)
    expect(parsed.route).toBe('/media?request=42')
    expect(matchesNotificationFilter(parsed, 'media')).toBe(true)

    const read = parseNotification({
      id: 8,
      title: parsed.title,
      message: parsed.message,
      is_read: true,
      category: 'media_evaluation',
      action_type: 'view_gallery',
      action_ref_id: 42,
    })
    expect(read.unread).toBe(false)
  })
})

describe('admin gallery event selection from a coverage notification', () => {
  const uploadedPhoto = asset({ id: 1, fileName: 'opening.jpg', isVideo: false })
  const uploadedVideo = asset({ id: 2, fileName: 'clip.mp4', isVideo: true })
  const otherEvent = asset({
    id: 3,
    fileName: 'other.jpg',
    isVideo: false,
    requestId: 99,
    eventName: 'Other Event',
    albumName: 'Other Event',
  })

  it('selects the matching event album and shows its uploaded coverage', () => {
    const items = [uploadedPhoto, uploadedVideo, otherEvent]
    const albums = buildAlbums(items)
    const album = galleryAlbumForRequest(albums, 42)
    expect(album?.id).toBe(albumKey('Campus Fair', 42))
    expect(galleryCoverageForRequest(items, albums, 42).map((row) => row.fileName).sort()).toEqual([
      'clip.mp4',
      'opening.jpg',
    ])
  })

  it('returns no album when the event media is unavailable', () => {
    const albums = buildAlbums([otherEvent])
    expect(galleryAlbumForRequest(albums, 42)).toBeNull()
    expect(galleryCoverageForRequest([otherEvent], albums, 42)).toEqual([])
  })
})
