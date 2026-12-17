export type EmailAccountStatus = 'active' | 'reauth_required' | 'disconnected'

export interface ConnectedEmailAccount {
  id: string
  provider: string
  region_domain: string
  email_address: string
  display_name: string | null
  provider_account_id: string | null
  scopes: string[]
  token_expires_at: string
  sync_cursor: string | null
  status: EmailAccountStatus
  last_error: string | null
  last_synced_at: string | null
  is_default_sender: boolean
  connected_by: string
  created_at: string
  updated_at: string
  message_count: number
}

export interface EmailAccountsResponse {
  oauth_configured: boolean
  provider: string
  region_domain: string
  accounts_domain: string
  mail_api_base: string
  redirect_uri: string
  scopes: string[]
  accounts: ConnectedEmailAccount[]
}

export interface EmailOAuthAuthorizeResponse {
  authorization_url: string
  state: string
  expires_in: number
  scopes: string[]
  region_domain: string
}

export type EmailDirection = 'inbound' | 'outbound'

export type EmailQuoteParseStatus = 'extracted' | 'no_quote_found'

export type EmailAttachmentTextStatus =
  | 'extracted'
  | 'no_text'
  | 'unsupported'
  | 'failed'
  | 'quarantined'
  | 'too_large'
  | 'download_failed'
  | 'not_attempted'

export type EmailAttachmentScanStatus = 'skipped' | 'clean' | 'infected' | 'unavailable'

export interface EmailAttachment {
  attachment_id: string
  filename: string
  content_type: string
  size: number | null
  inline: boolean
  supported: boolean
  scan_status: EmailAttachmentScanStatus
  text_status: EmailAttachmentTextStatus
  text_chars: number
  text_preview?: string | null
  page_count: number | null
  table_count: number | null
  ocr_pages: number | null
  error: string | null
}

export interface EmailQuoteLine {
  position_number: string | null
  description: string
  quantity: string | null
  unit: string | null
  unit_price_net: string | null
  total_net: string | null
  minimum_order_quantity: string | null
  pack_size?: number | null
  volume_tiers?: { min_quantity: string; unit_price_net: string }[]
  lead_time_text: string | null
  source: string
}

export interface ParsedSupplierQuote {
  line_items: EmailQuoteLine[]
  quote_reference: string | null
  total_amount_net: string | null
  lead_time_days: number | null
  lead_time_text: string | null
  minimum_order_quantity: string | null
  payment_terms: string | null
  quotation_validity: string | null
  incoterms?: string | null
  currency: string
  confidence: number
  source_evidence: string[]
}

export interface EmailMessage {
  id: string
  account_id: string | null
  provider_message_id: string
  provider_thread_id: string | null
  folder_id: string | null
  direction: EmailDirection
  from_email: string
  from_name: string | null
  to_emails: string[]
  cc_emails: string[]
  subject: string
  snippet: string
  body_text: string | null
  received_at: string
  is_unread: boolean
  has_attachments: boolean
  attachments: EmailAttachment[]
  parsed_quote: ParsedSupplierQuote | null
  quote_parse_status: EmailQuoteParseStatus | null
  draft_offer_id: string | null
  draft_offer_number: string | null
  draft_offer_status: string | null
  supplier_quote_id?: string | null
  supplier_quote_reference?: string | null
  supplier_quote_status?: string | null
  matched_supplier_id: string | null
  matched_supplier_name: string | null
  matched_tender_id: string | null
  matched_tender_number: string | null
  created_at: string
}

export interface EmailMessagesResponse {
  messages: EmailMessage[]
  count: number
  limit: number
  offset: number
}

export interface EmailSyncResult {
  account_id: string
  fetched: number
  stored: number
  supplier_linked: number
  tender_linked: number
  last_received_at: string | null
  attachments_scanned: number
  quotes_extracted: number
  draft_offers_created: number
  supplier_quotes_created?: number
}

export interface EmailSyncAccountStatus {
  id: string
  email_address: string
  status: EmailAccountStatus
  last_synced_at: string | null
}

export interface EmailSyncStatusResponse {
  sync_due_after_seconds: number
  accounts: EmailSyncAccountStatus[]
}

export interface EmailReparseResponse {
  status: EmailQuoteParseStatus
  draft_offer_created?: boolean
  supplier_quote_created?: boolean
  supplier_quote_updated?: boolean
  updated?: boolean
  skipped_reason?: string | null
  warning?: string | null
  supplier_quote_id?: string | null
  message: EmailMessage
}

export interface EmailLinkResponse extends EmailReparseResponse {
  tender_id: string
}

export interface EmailSendInput {
  to_emails: string[]
  cc_emails?: string[]
  subject: string
  body_text: string
  reply_to_message_id?: string | undefined
  tender_id?: string | undefined
}

export interface EmailSendResponse {
  status: string
  message: EmailMessage
}
