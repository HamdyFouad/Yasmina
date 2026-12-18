export type WinnerSizeTier = 'small' | 'medium' | 'large'
export type MarketView = 'winners' | 'awards'

export interface BundeslandDistribution {
  bundesland: string
  count: number
  share_pct: number
  total_awarded_value_net: string
}

export interface SizeDistribution {
  size_tier: WinnerSizeTier
  winners_count: number
}

export interface WinnerStateBreakdown {
  bundesland: string
  count: number
  share_pct: number
  total_awarded_value_net: string
}

export interface WinnerYearBreakdown {
  year: number
  wins_count: number
  total_awarded_value_net: string
}

export interface WinnerTopAuthority {
  contracting_authority: string
  wins_count: number
}

export interface MarketWinner {
  winner_normalized_key: string
  winner_name: string
  wins_count: number
  overall_wins_count: number
  win_share_count_pct: number
  total_awarded_value_net: string
  overall_total_awarded_value_net: string
  win_share_value_pct: number
  estimated_size_tier: WinnerSizeTier
  latest_award_date: string | null
  bundesland_breakdown: WinnerStateBreakdown[]
  yearly_breakdown: WinnerYearBreakdown[]
  top_authorities: WinnerTopAuthority[]
  linked_supplier_id: string | null
  winner_email: string | null
  winner_phone: string | null
  winner_website: string | null
  winner_street: string | null
  winner_postal_code: string | null
  winner_city: string | null
  winner_bundesland: string | null
  winner_country: string
  latest_award_id?: string | null
}

export interface MarketAward {
  id: string
  source_portal: string
  source_notice_id: string
  tender_reference: string | null
  title: string | null
  winner_name: string
  winner_normalized_key: string
  winner_city: string | null
  winner_postal_code: string | null
  winner_bundesland: string | null
  winner_country: string
  winner_email: string | null
  winner_phone: string | null
  winner_website: string | null
  winner_street: string | null
  contracting_authority: string | null
  authority_city: string | null
  authority_bundesland: string | null
  cpv_codes: string[]
  category_label: string | null
  award_date: string | null
  award_year: number | null
  awarded_value_net: string | null
  currency: string
  notice_url: string | null
  estimated_size_tier: WinnerSizeTier
  winner_overall_wins_count: number
  linked_supplier_id: string | null
  has_outreach_draft: boolean
}

export interface MarketTopWinner {
  winner_name: string
  wins_count: number
  win_share_count_pct: number
  estimated_size_tier: WinnerSizeTier
}

export interface MarketAnalytics {
  summary: {
    total_awarded_tenders: number
    unique_winners: number
    total_awarded_value_net: string
    top_winner: MarketTopWinner | null
  }
  bundesland_distribution: BundeslandDistribution[]
  size_distribution: SizeDistribution[]
  filters: Record<string, unknown>
}

export interface MarketWinnerList {
  winners: MarketWinner[]
  count: number
  limit: number
  offset: number
}

export interface MarketAwardList {
  awards: MarketAward[]
  count: number
  limit: number
  offset: number
}

export type WinnerSort =
  | 'wins_count'
  | 'total_awarded_value_net'
  | 'win_share_count_pct'
  | 'latest_award_date'
  | 'winner_name'
export type AwardSort =
  | 'award_date'
  | 'awarded_value_net'
  | 'winner_name'
  | 'winner_bundesland'
  | 'title'

export interface MarketFilters {
  year?: number
  bundesland?: string
  size_tier?: WinnerSizeTier
  search?: string
  cpv_categories?: string
  cpv_codes?: string
  select_all?: boolean
}

export interface OutreachDraft {
  recipient_email: string
  recipient_name: string
  subject: string
  body: string
  language: 'de' | 'de_en'
  status: 'draft' | 'pending_review' | 'sent'
  generated_at?: string
  updated_at?: string
  award_id?: string
  tender_reference?: string | null
  notice_url?: string | null
  zoho_saved?: boolean
  zoho_error?: string | null
}

export interface AwardSyncYear {
  year: number
  fetched: number
  inserted: number
  updated: number
  error: string | null
  warning?: string | null
  total_available?: number | null
  pages?: number | null
  notices?: number | null
  skipped?: number | null
  skipped_missing_winner?: number | null
  skipped_missing_id?: number | null
  broadened_cpv?: { from: string; to: string }[]
}

export interface AwardSyncResult {
  years: number[]
  fetched: number
  inserted: number
  updated: number
  errors: string[]
  warnings?: string[]
  per_year?: AwardSyncYear[]
}

export interface PromoteResult {
  supplier: { id: string; name: string; relationship_type: string | null }
  linked_awards: number
  winner_normalized_key?: string
  created: boolean
}
