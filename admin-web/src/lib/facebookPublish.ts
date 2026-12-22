import type { BulkPublishResult, FacebookConfigStatus } from '../api/eventMedia'
import type { MediaAsset } from './mediaLibrary'

export const MAX_FACEBOOK_FEED_PHOTOS = 10

export function facebookPhotoCount(items: MediaAsset[]): number {
  return items.filter((item) => item.isPhoto).length
}

/** Graph auto-post can be attempted when Page ID and token are present and the last check did not fail. */
export function facebookGraphPublishReady(config: FacebookConfigStatus | null | undefined): boolean {
  if (!config) return false
  if (!config.page_id_set || !config.access_token_set) return false
  if (config.page_token_valid === false) return false
  return true
}

export function facebookPublishBlockReason(
  items: MediaAsset[],
  config: FacebookConfigStatus | null | undefined,
): string | null {
  const photos = facebookPhotoCount(items)
  if (photos > MAX_FACEBOOK_FEED_PHOTOS) {
    return 'Select a maximum of 10 photos for one grouped Facebook post. The entire batch was not published.'
  }
  if (!facebookGraphPublishReady(config) && items.length > 1) {
    if (config?.access_token_set && config.page_token_valid === false) {
      return (
        config.health?.last_error ||
        config.reminder ||
        'Facebook Page access token is not valid. Use a Page token from me/accounts, then check the connection.'
      )
    }
    return (
      config?.reminder ||
      'Bulk auto-post needs a Facebook Page access token. Publish one best pick at a time with browser share, or add the Page token and check the connection.'
    )
  }
  return null
}

export function summarizeFacebookPublishResult(result: BulkPublishResult): {
  summary: string
  hadFailure: boolean
} {
  const parts = [`${result.succeeded} published`]
  if (result.failed > 0) parts.push(`${result.failed} failed`)
  if (result.skipped > 0) parts.push(`${result.skipped} skipped`)
  const firstError = result.results?.find((row) => row.status === 'failed' && row.error)?.error
  const groupedNote =
    result.feed_grid && result.group_size
      ? ` as one Facebook grid post (${result.group_size} photos)`
      : ''
  const summary = firstError
    ? `Facebook publish: ${parts.join(', ')}. ${firstError}`
    : `Facebook publish complete: ${parts.join(', ')}${groupedNote}.`
  return {
    summary,
    hadFailure: result.failed > 0 || Boolean(firstError),
  }
}
