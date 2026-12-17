import { api } from '@/lib/api-client'
import type {
  ConnectedEmailAccount,
  EmailAccountsResponse,
  EmailAttachment,
  EmailMessage,
  EmailMessagesResponse,
  EmailLinkResponse,
  EmailOAuthAuthorizeResponse,
  EmailReparseResponse,
  EmailSendInput,
  EmailSendResponse,
  EmailSyncResult,
  EmailSyncStatusResponse,
} from '@/types/email'

export async function fetchEmailAccounts(): Promise<EmailAccountsResponse> {
  const response = await api.get<EmailAccountsResponse>('/email-accounts')
  return response.data
}

export async function authorizeZohoMail(): Promise<EmailOAuthAuthorizeResponse> {
  const response = await api.post<EmailOAuthAuthorizeResponse>('/email-accounts/zoho/authorize')
  return response.data
}

export async function syncEmailAccount(accountId: string): Promise<EmailSyncResult> {
  const response = await api.post<EmailSyncResult>(`/email-accounts/${accountId}/sync`)
  return response.data
}

export async function fetchEmailSyncStatus(): Promise<EmailSyncStatusResponse> {
  const response = await api.get<EmailSyncStatusResponse>('/email-accounts/sync-status')
  return response.data
}

export async function reparseEmailMessage(messageId: string): Promise<EmailReparseResponse> {
  const response = await api.post<EmailReparseResponse>(
    `/email-accounts/messages/${messageId}/reparse`,
  )
  return response.data
}

export async function linkEmailMessage(
  messageId: string,
  tenderId: string,
): Promise<EmailLinkResponse> {
  const response = await api.post<EmailLinkResponse>(
    `/email-accounts/messages/${encodeURIComponent(messageId)}/link`,
    { tender_id: tenderId },
  )
  return response.data
}

export async function markEmailRead(messageId: string): Promise<{ id: string; is_unread: boolean }> {
  const response = await api.post<{ id: string; is_unread: boolean }>(
    `/email-accounts/messages/${messageId}/read`,
  )
  return response.data
}

export async function sendEmail(
  accountId: string,
  input: EmailSendInput,
): Promise<EmailSendResponse> {
  const response = await api.post<EmailSendResponse>(`/email-accounts/${accountId}/send`, input)
  return response.data
}

export async function disconnectEmailAccount(
  accountId: string,
): Promise<{ status: string; account: ConnectedEmailAccount }> {
  const response = await api.delete<{ status: string; account: ConnectedEmailAccount }>(
    `/email-accounts/${accountId}`,
  )
  return response.data
}

export interface EmailMessageQuery {
  accountId?: string | undefined
  tenderId?: string | undefined
  direction?: 'inbound' | 'outbound' | undefined
  supplierReplies?: boolean | undefined
  linked?: boolean | undefined
  unlinked?: boolean | undefined
  limit?: number | undefined
  offset?: number | undefined
}

export async function fetchEmailMessages(
  query: EmailMessageQuery = {},
): Promise<EmailMessagesResponse> {
  const params: Record<string, string | number | boolean> = {}
  if (query.accountId) params.account_id = query.accountId
  if (query.tenderId) params.tender_id = query.tenderId
  if (query.direction) params.direction = query.direction
  if (query.supplierReplies) params.supplier_replies = true
  if (query.linked) params.linked = true
  if (query.unlinked) params.unlinked = true
  if (query.limit) params.limit = query.limit
  if (query.offset !== undefined) params.offset = query.offset
  const response = await api.get<EmailMessagesResponse>('/email-accounts/messages', { params })
  return response.data
}

export type { EmailMessage }

export interface EmailAttachmentBlob {
  blob: Blob
  filename: string
  contentType: string
}

function dispositionFilename(header: string | null | undefined): string | null {
  if (!header) return null
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(header)?.[1]
  const plain = /filename="?([^";]+)"?/i.exec(header)?.[1]
  const raw = encoded ?? plain
  if (raw === undefined) return null
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

export async function fetchEmailAttachment(
  messageId: string,
  attachment: EmailAttachment,
  download = false,
): Promise<EmailAttachmentBlob> {
  const response = await api.get<Blob>(
    `/email-accounts/messages/${encodeURIComponent(messageId)}/attachments/${encodeURIComponent(
      attachment.attachment_id,
    )}`,
    {
      params: download ? { download: true } : {},
      responseType: 'blob',
    },
  )
  const header = response.headers['content-disposition']
  const filename =
    dispositionFilename(typeof header === 'string' ? header : null) ?? attachment.filename
  const contentType =
    typeof response.headers['content-type'] === 'string' && response.headers['content-type']
      ? response.headers['content-type']
      : attachment.content_type || 'application/octet-stream'
  return { blob: response.data, filename, contentType }
}
