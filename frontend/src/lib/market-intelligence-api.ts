import { api } from '@/lib/api-client'
import { LONG_RUNNING_REQUEST_TIMEOUT_MS } from '@/lib/env'
import type {
  AwardSyncResult,
  MarketAnalytics,
  MarketAwardList,
  MarketFilters,
  MarketWinnerList,
  OutreachDraft,
  PromoteResult,
  WinnerSort,
} from '@/types/market-intelligence'

export interface WinnerQuery extends MarketFilters {
  sort_by?: WinnerSort
  sort_dir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

export interface AwardQuery extends MarketFilters {
  sort_by?: 'award_date' | 'awarded_value_net' | 'winner_name' | 'winner_bundesland' | 'title'
  sort_dir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

function params(query: object): Record<string, string | number | boolean> {
  const result: Record<string, string | number | boolean> = {}
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') {
      result[key] = value as string | number | boolean
    }
  }
  return result
}

export async function fetchAwardYears(): Promise<number[]> {
  const response = await api.get<{ years: number[] }>('/market-intelligence/years')
  return response.data.years
}

export async function fetchWinners(query: WinnerQuery): Promise<MarketWinnerList> {
  const response = await api.get<MarketWinnerList>('/market-intelligence/winners', {
    params: params(query),
  })
  return response.data
}

export async function fetchAwards(query: AwardQuery): Promise<MarketAwardList> {
  const response = await api.get<MarketAwardList>('/market-intelligence/awards', {
    params: params(query),
  })
  return response.data
}

export async function fetchMarketAnalytics(filters: MarketFilters): Promise<MarketAnalytics> {
  const response = await api.get<MarketAnalytics>('/market-intelligence/analytics', {
    params: params(filters),
  })
  return response.data
}

export async function syncAwards(input: {
  year?: number
  keyword?: string
  cpv_categories?: string[]
  cpv_codes?: string[]
  select_all?: boolean
}): Promise<AwardSyncResult> {
  const response = await api.post<AwardSyncResult>('/market-intelligence/sync', input, {
    timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
  })
  return response.data
}

export async function promoteWinner(
  awardId: string,
  relationshipType: 'subcontracting_partner' | 'supplier' | 'competitor',
): Promise<PromoteResult> {
  const response = await api.post<PromoteResult>(
    `/market-intelligence/${awardId}/promote-supplier`,
    { relationship_type: relationshipType },
  )
  return response.data
}

export async function generateOutreachDraft(
  awardId: string,
  language: 'de' | 'de_en',
  saveToZoho = false,
): Promise<OutreachDraft> {
  const response = await api.post<OutreachDraft>(
    `/market-intelligence/${awardId}/draft-outreach`,
    { language, save_to_zoho: saveToZoho },
  )
  return response.data
}

export async function saveOutreachDraft(
  awardId: string,
  draft: Pick<OutreachDraft, 'recipient_email' | 'subject' | 'body' | 'language'>,
  saveToZoho = false,
): Promise<OutreachDraft> {
  const response = await api.put<OutreachDraft>(
    `/market-intelligence/${awardId}/draft-outreach`,
    {
      recipient_email: draft.recipient_email || null,
      subject: draft.subject,
      body: draft.body,
      language: draft.language,
      status: 'pending_review',
      save_to_zoho: saveToZoho,
    },
  )
  return response.data
}

export async function sendOutreachDraft(
  awardId: string,
  draft: Pick<OutreachDraft, 'recipient_email' | 'subject' | 'body'> & {
    language?: OutreachDraft['language']
    confirm: true
  },
): Promise<{ status: string }> {
  const response = await api.post<{ status: string }>(
    `/market-intelligence/${awardId}/draft-outreach/send`,
    draft,
  )
  return response.data
}
