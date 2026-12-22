import { describe, expect, it } from 'vitest'
import type { BulkPublishResult, FacebookConfigStatus } from '../api/eventMedia'
import type { MediaAsset } from './mediaLibrary'
import {
  facebookGraphPublishReady,
  facebookPhotoCount,
  facebookPublishBlockReason,
  summarizeFacebookPublishResult,
} from './facebookPublish'

function asset(id: number, overrides: Partial<MediaAsset> = {}): MediaAsset {
  return {
    id,
    fileName: `p${id}.jpg`,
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

const ready: FacebookConfigStatus = {
  configured: true,
  browser_share_available: true,
  page_id_set: true,
  access_token_set: true,
  page_token_valid: true,
  missing: [],
  reminder: 'Graph API ready.',
}

describe('facebook publish batch rules', () => {
  it('accepts three eligible photos', () => {
    const items = [asset(1), asset(2), asset(3)]
    expect(facebookPhotoCount(items)).toBe(3)
    expect(facebookPublishBlockReason(items, ready)).toBeNull()
  })

  it('rejects a batch with more than 10 photos', () => {
    const items = Array.from({ length: 11 }, (_, i) => asset(i + 1))
    expect(facebookPublishBlockReason(items, ready)).toMatch(/maximum of 10 photos/i)
  })

  it('treats an unverified but present Page token as Graph-ready so the backend can validate it', () => {
    expect(
      facebookGraphPublishReady({
        ...ready,
        configured: false,
        page_token_valid: null,
      }),
    ).toBe(true)
  })

  it('blocks bulk Graph publish when the last token check failed', () => {
    const config: FacebookConfigStatus = {
      ...ready,
      configured: false,
      page_token_valid: false,
      health: {
        connection_status: 'needs_attention',
        last_error: 'Token is for another account, not your Page.',
      },
    }
    expect(facebookGraphPublishReady(config)).toBe(false)
    expect(facebookPublishBlockReason([asset(1), asset(2)], config)).toMatch(/another account/i)
  })

  it('summarizes grouped success and batch failure for the Admin UI', () => {
    const success: BulkPublishResult = {
      results: [
        { media_id: 1, status: 'published', facebook_post_id: 'page_1', publish_mode: 'multi_photo_post' },
        { media_id: 2, status: 'published', facebook_post_id: 'page_1', publish_mode: 'multi_photo_post' },
        { media_id: 3, status: 'published', facebook_post_id: 'page_1', publish_mode: 'multi_photo_post' },
      ],
      succeeded: 3,
      failed: 0,
      skipped: 0,
      total: 3,
      feed_grid: true,
      group_size: 3,
      feed_post_count: 1,
    }
    const ok = summarizeFacebookPublishResult(success)
    expect(ok.hadFailure).toBe(false)
    expect(ok.summary).toContain('3 published')
    expect(ok.summary).toContain('one Facebook grid post')
    expect(ok.summary).not.toMatch(/album|separate posts/i)

    const failed: BulkPublishResult = {
      results: [
        { media_id: 1, status: 'failed', error: 'Grouped Facebook publishing failed: Facebook API error.' },
        { media_id: 2, status: 'failed', error: 'Grouped Facebook publishing failed: Facebook API error.' },
      ],
      succeeded: 0,
      failed: 2,
      skipped: 0,
      total: 2,
      fallback_sequential: false,
    }
    const bad = summarizeFacebookPublishResult(failed)
    expect(bad.hadFailure).toBe(true)
    expect(bad.summary).toContain('2 failed')
    expect(bad.summary).toContain('Grouped Facebook publishing failed')
  })
})
