import { api } from '@/lib/api-client'
import { API_BASE_URL } from '@/lib/env'

export const BRANDING_QUERY_KEY = ['branding'] as const
export const BRAND_TAGLINE = 'By H & A'

export interface BrandingInfo {
  brand_name: string
  tagline: string
  has_custom_logo: boolean
  logo_url: string | null
  version: string | null
  filename: string | null
  content_type: string | null
  size: number | null
  updated_at: string | null
}

export async function fetchBranding(): Promise<BrandingInfo> {
  const response = await api.get<BrandingInfo>('/branding')
  return response.data
}

export function customLogoUrl(branding: BrandingInfo | undefined): string | null {
  if (branding === undefined || !branding.has_custom_logo || !branding.version) {
    return null
  }
  return `${API_BASE_URL}/branding/logo?v=${encodeURIComponent(branding.version)}`
}

export async function uploadBrandingLogo(file: File): Promise<BrandingInfo> {
  const form = new FormData()
  form.append('file', file, file.name)
  const response = await api.put<BrandingInfo>('/branding/logo', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return response.data
}

export async function resetBrandingLogo(): Promise<BrandingInfo> {
  const response = await api.delete<BrandingInfo>('/branding/logo')
  return response.data
}
