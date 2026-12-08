import type { PrivateFitVerdict, PrivateSourceStatus } from '@/types/private-purchases'

export const STATUS_LABELS: Record<string, string> = {
  new: 'New',
  reviewed: 'Reviewed',
  contacted: 'Contacted',
  promoted: 'Promoted',
  archived: 'Archived',
}

export const TYPE_LABELS: Record<string, string> = {
  private_rfp: 'Private RFP',
  corporate_buyer_portal: 'Buyer portal',
  private_supplier: 'Private supplier',
}

export const COMPANY_TYPE_LABELS: Record<string, string> = {
  private_enterprise: 'Private enterprise',
  manufacturer: 'Manufacturer',
  wholesaler: 'Wholesaler',
  hospitality_healthcare: 'Hospitality / Healthcare',
  facility_service: 'Facility service',
  b2b_marketplace: 'B2B marketplace',
  other: 'Other',
}

export const SOURCE_STATUS_LABELS: Record<PrivateSourceStatus, string> = {
  new: 'Not fetched yet',
  ok: 'Fetched',
  partial: 'Partial fetch',
  robots_denied: 'Robots blocked',
  blocked: 'Blocked (401/403/429)',
  unreachable: 'Unreachable',
  error: 'Error',
}

export const FIT_VERDICT_LABELS: Record<PrivateFitVerdict, string> = {
  pursue: 'Worth pursuing',
  review: 'Needs review',
  skip: 'Low fit',
}

export function fitVerdictTone(verdict: PrivateFitVerdict | null): Tone {
  if (verdict === 'pursue') return 'success'
  if (verdict === 'review') return 'warning'
  if (verdict === 'skip') return 'secondary'
  return 'outline'
}

export type Tone = 'default' | 'secondary' | 'warning' | 'success' | 'outline'

export function statusTone(status: string): Tone {
  if (status === 'new') return 'default'
  if (status === 'contacted') return 'warning'
  if (status === 'promoted') return 'success'
  return 'secondary'
}

export function sourceTone(status: PrivateSourceStatus): Tone {
  if (status === 'ok') return 'success'
  if (status === 'partial') return 'warning'
  if (status === 'new') return 'default'
  if (status === 'robots_denied') return 'secondary'
  return 'warning'
}
