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

export interface EmailMessage {
  id: string
  account_id: string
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
