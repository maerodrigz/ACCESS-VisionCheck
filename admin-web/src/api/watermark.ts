import { apiRequest, apiUpload, API_BASE } from './client'

export type WatermarkLogo = {
  id: number
  slug: string
  display_name: string
  file_url: string
  kind: string
  is_builtin: boolean
  is_enabled: boolean
  deletable: boolean
  can_disable: boolean
}

export type WatermarkSettings = {
  enabled: boolean
  placement: string
  logo_diameter_px: number
  spacing_px: number
  margin_px: number
  opacity: number
  show_circle_border: boolean
  circle_background: boolean
  access_mandatory: boolean
}

export type RequestWatermarkPayload = {
  request_id: number
  access_logo: WatermarkLogo | null
  selected_optional_logo_ids: number[]
  selected_optional_logos: WatermarkLogo[]
  available_logos: WatermarkLogo[]
  settings: WatermarkSettings
}

export function resolveLogoUrl(path: string | null | undefined): string {
  if (!path) return ''
  if (path.startsWith('http://') || path.startsWith('https://')) return path
  const origin = API_BASE.replace(/\/api\/?$/, '')
  if (path.startsWith('/')) return `${origin}${path}`
  return path
}

export function fetchWatermarkLogos() {
  return apiRequest<{ logos: WatermarkLogo[]; settings: WatermarkSettings }>('/admin/watermark/logos')
}

export function fetchWatermarkSettings() {
  return apiRequest<WatermarkSettings>('/admin/watermark/settings')
}

export function saveWatermarkSettings(body: Partial<WatermarkSettings>) {
  return apiRequest<{ message: string } & WatermarkSettings>('/admin/watermark/settings', {
    method: 'PATCH',
    body: JSON.stringify(body),
  })
}

export function uploadWatermarkLogo(file: File, displayName: string) {
  return apiUpload<{ message: string; logo: WatermarkLogo }>('/admin/watermark/logos', file, {
    display_name: displayName,
  })
}

export function updateWatermarkLogo(
  logoId: number,
  body: { display_name?: string; is_enabled?: boolean },
) {
  return apiRequest<{ message: string; logo: WatermarkLogo }>(`/admin/watermark/logos/${logoId}`, {
    method: 'PATCH',
    body: JSON.stringify(body),
  })
}

export function deleteWatermarkLogo(logoId: number) {
  return apiRequest<{ message: string }>(`/admin/watermark/logos/${logoId}`, {
    method: 'DELETE',
  })
}

export function fetchRequestWatermark(requestId: number) {
  return apiRequest<RequestWatermarkPayload>(`/admin/watermark/requests/${requestId}`)
}

export function saveRequestWatermarkLogos(requestId: number, logoIds: number[]) {
  return apiRequest<RequestWatermarkPayload & { message: string; saved_count: number }>(
    `/admin/watermark/requests/${requestId}/logos`,
    {
      method: 'PUT',
      body: JSON.stringify({ logo_ids: logoIds }),
    },
  )
}

export function retryMediaWatermark(mediaId: number) {
  return apiRequest<{
    message: string
    media_id: number
    watermark_status: string | null
    watermarked_file_url: string | null
    original_file_url: string | null
  }>(`/admin/watermark/media/${mediaId}/retry`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
}
