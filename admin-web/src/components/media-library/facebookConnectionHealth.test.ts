import { describe, expect, it } from 'vitest'
import type { FacebookConfigStatus } from '../../api/eventMedia'
import {
  facebookConnectionDisplayStatus,
  facebookConnectionStatusLabel,
  sanitizeFacebookHealthError,
} from './FacebookConnectionHealth'

const cachedConnected: FacebookConfigStatus = {
  configured: true,
  browser_share_available: true,
  page_id_set: true,
  access_token_set: true,
  page_token_valid: true,
  missing: [],
  reminder: 'ok',
  health: {
    connection_status: 'connected',
    page_id: '1202339146306816',
    page_name: 'Active Certified Computer-Enhanced Student Society - Access',
    last_verified_at: '2026-11-15T02:00:00Z',
    last_ok: true,
    last_error: null,
    expiry_visibility: 'unknown',
    expiry_label: 'Expiration not confirmed',
  },
}

describe('Facebook connection health display', () => {
  it('does not claim Connected from cached status alone', () => {
    expect(facebookConnectionDisplayStatus(cachedConnected, false)).toBe('unknown')
    expect(facebookConnectionStatusLabel('unknown')).toBe('Unknown')
  })

  it('shows Connected only after a live check succeeds', () => {
    expect(facebookConnectionDisplayStatus(cachedConnected, true)).toBe('connected')
    expect(facebookConnectionStatusLabel('connected')).toBe('Connected')
  })

  it('shows Failed after a live check fails', () => {
    const failed: FacebookConfigStatus = {
      ...cachedConnected,
      configured: false,
      page_token_valid: false,
      health: {
        ...cachedConnected.health!,
        connection_status: 'needs_attention',
        last_ok: false,
        last_error: 'Token is for another account, not your Page.',
      },
    }
    expect(facebookConnectionDisplayStatus(failed, true)).toBe('failed')
    expect(facebookConnectionStatusLabel('failed')).toBe('Failed')
  })

  it('redacts token-like values from UI errors', () => {
    const sanitized = sanitizeFacebookHealthError(
      'Invalid OAuth access token EAABSecretValue123 and access_token=hidden',
    )
    expect(sanitized).not.toMatch(/EAABSecretValue123/)
    expect(sanitized).not.toMatch(/hidden/)
    expect(sanitized).toMatch(/redacted/)
  })
})
