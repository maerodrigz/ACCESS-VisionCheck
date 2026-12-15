import { describe, expect, it } from 'vitest'
import { canPublishToFacebook, type MediaAsset } from './mediaLibrary'

function asset(overrides: Partial<MediaAsset>): MediaAsset {
  return {
    id: 1,
    fileName: 'a.jpg',
    fileType: 'photo',
    fileUrl: 'https://example.com/a.jpg',
    originalFileUrl: 'https://example.com/a.jpg',
    watermarkStatus: null,
    eventName: 'Event',
    albumName: 'Event',
    uploaderName: 'Member',
    uploadedBy: 1,
    uploadedAt: new Date('2026-01-01T00:00:00Z'),
    requestId: 10,
    mediaCategory: 'event_documentation',
    approvalStatus: 'approved',
    approvalRejectionReason: null,
    facebookPublishStatus: 'not_published',
    facebookPostId: null,
    facebookPublishedAt: null,
    eventDate: null,
    eventDescription: null,
    isBestShot: true,
    isVideo: false,
    isPhoto: true,
    thumbnailUrl: 'https://example.com/a.jpg',
    originalStreamUrl: null,
    mediaTypeLabel: 'Photo',
    uploaderRoleLabel: 'Member',
    publishedStatusLabel: 'Not published',
    approvalStatusLabel: 'Approved',
    formatLabel: 'JPG',
    estimatedFileSize: '-',
    resolutionLabel: '-',
    uploadDateLabel: 'Jan 1, 2026',
    isPublished: false,
    ...overrides,
  }
}

describe('canPublishToFacebook', () => {
  it('allows approved best-shot event media', () => {
    expect(canPublishToFacebook(asset({}))).toBe(true)
  })

  it('blocks pending even when starred as best shot', () => {
    expect(
      canPublishToFacebook(
        asset({ approvalStatus: 'pending', approvalStatusLabel: 'Pending', isBestShot: true }),
      ),
    ).toBe(false)
  })

  it('blocks rejected media', () => {
    expect(
      canPublishToFacebook(
        asset({ approvalStatus: 'rejected', approvalStatusLabel: 'Rejected', isBestShot: true }),
      ),
    ).toBe(false)
  })

  it('blocks legacy not_applicable media', () => {
    expect(
      canPublishToFacebook(
        asset({
          approvalStatus: 'not_applicable',
          approvalStatusLabel: 'N/A',
          isBestShot: true,
        }),
      ),
    ).toBe(false)
  })
})
