import type { ManualTenderPositionInput, Tender } from '@/types/domain'

export type PrivateRecordType =
  | 'private_rfp'
  | 'private_supplier'
  | 'corporate_buyer_portal'

export type PrivateCompanyType =
  | 'private_enterprise'
  | 'manufacturer'
  | 'wholesaler'
  | 'hospitality_healthcare'
  | 'facility_service'
  | 'b2b_marketplace'
  | 'other'

export type PrivateOpportunityStatus =
  | 'new'
  | 'reviewed'
  | 'contacted'
  | 'promoted'
  | 'archived'

export type PrivateFitVerdict = 'pursue' | 'review' | 'skip'

export interface PrivateFitFinding {
  code: string
  label: string
  detail: string
}

export type PrivateTypeFilter = 'all' | 'buyer' | 'private_supplier'

export interface PrivateOpportunity {
  id: string
  record_type: PrivateRecordType
  source_domain: string
  source_url: string
  source_label: string | null
  company_name: string
  company_type: PrivateCompanyType
  title: string | null
  description: string | null
  street: string | null
  postal_code: string | null
  city: string | null
  bundesland: string | null
  country: string
  contact_email: string | null
  contact_phone: string | null
  website: string | null
  portal_registration_url: string | null
  cpv_categories: string[]
  cpv_codes: string[]
  matched_keywords: string[]
  deadline_date: string | null
  estimated_volume_net: string | null
  currency: string
  status: PrivateOpportunityStatus
  qualification_score: number | null
  fit_verdict: PrivateFitVerdict | null
  fit_reasons: PrivateFitFinding[]
  risk_flags: PrivateFitFinding[]
  qualification_summary: string | null
  qualified_at: string | null
  qualification_profile_version: number | null
  linked_supplier_id: string | null
  linked_customer_id: string | null
  linked_tender_id?: string | null
  outreach_draft_json: PrivateOutreachDraft | null
  raw_metadata: Record<string, unknown>
  discovered_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface PrivateStats {
  total: number
  private_rfp: number
  corporate_buyer_portal: number
  private_supplier: number
  buyer_portals: number
  pursue: number
  review: number
  skip: number
  unqualified: number
  average_score: number | null
  top_bundeslaender: { bundesland: string; count: number }[]
}

export interface PrivateListResponse {
  opportunities: PrivateOpportunity[]
  count: number
  limit: number
  offset: number
  stats: PrivateStats
  filters: Record<string, string | null>
}

export interface PrivateDiscoveryResult {
  queries: string[]
  results: number
  stored: number
  inserted: number
  updated: number
  skipped: number
  errors: string[]
  sources?: PrivateSourceFetchResult | null
  qualification?: PrivateQualificationRun | null
}

export interface PrivateQualificationRun {
  evaluated: number
  skipped: number
  errors: { opportunity_id: string; error: string }[]
  pursue: number
  review: number
  skip: number
  profile_version?: number
}

export interface PrivateImportSummary {
  filename: string
  rows: number
  stored: number
  imported: number
  updated: number
  skipped: number
  errors: string[]
  record_types: Record<string, number>
  cpv_categories: string[]
  qualification?: PrivateQualificationRun | null
}

export type PrivateSourceStatus =
  | 'new'
  | 'ok'
  | 'partial'
  | 'robots_denied'
  | 'blocked'
  | 'unreachable'
  | 'error'

export interface PrivateSource {
  id: string
  name: string
  url: string
  source_domain: string
  record_type: PrivateRecordType
  cpv_categories: string[]
  cpv_codes: string[]
  bundesland: string | null
  notes: string | null
  enabled: boolean
  status: PrivateSourceStatus
  last_error: string | null
  last_fetched_at: string | null
  fetched_count: number
  inserted_count: number
  updated_count: number
  opportunity_count: number
  created_at: string | null
  updated_at: string | null
}

export interface PrivateSourceListResponse {
  sources: PrivateSource[]
  count: number
  enabled: number
}

export interface PrivateSourceRun {
  source_id: string
  name: string
  url: string
  status: PrivateSourceStatus
  fetched: number
  inserted: number
  updated: number
  errors: string[]
}

export interface PrivateSourceFetchResult {
  sources: PrivateSourceRun[]
  count: number
  fetched: number
  inserted: number
  updated: number
  skipped: number
  errors: string[]
}

export interface PrivateOutreachDraft {
  recipient_email: string
  recipient_name: string
  subject: string
  body: string
  language: 'de' | 'de_en'
  status: 'draft' | 'pending_review' | 'sent'
  generated_at?: string
  updated_at?: string
  opportunity_id?: string
  source_url?: string
}

export interface PrivateDraftResponse extends PrivateOutreachDraft {
  zoho_saved?: boolean
  zoho_error?: string | null
}

export interface PromoteCustomerResponse {
  customer: { id: string; name: string; city?: string }
  created: boolean
}

export interface PromoteSupplierResponse {
  supplier: { id: string; name: string; relationship_type?: string | null }
  created: boolean
}

export interface ConvertPrivateToTenderRequest {
  title?: string | null
  description?: string | null
  buyer_name?: string | null
  buyer_email?: string | null
  deadline_at?: string | null
  cpv_codes?: string[] | null
  bundesland?: string | null
  owner_id?: string | null
  positions?: ManualTenderPositionInput[] | null
}

export interface ConvertPrivateToTenderResponse {
  tender_id: string
  tender: Tender
  opportunity: PrivateOpportunity
  created: boolean
}
