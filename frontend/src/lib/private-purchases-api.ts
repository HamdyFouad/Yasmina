import { api } from '@/lib/api-client'
import { LONG_RUNNING_REQUEST_TIMEOUT_MS } from '@/lib/env'
import type { TenderCpvFilter } from '@/lib/tenders-api'
import type {
  PrivateDiscoveryResult,
  PrivateDraftResponse,
  PrivateImportSummary,
  PrivateListResponse,
  PrivateOpportunity,
  PrivateOpportunityStatus,
  PrivateOutreachDraft,
  PrivateSource,
  PrivateSourceFetchResult,
  PrivateSourceListResponse,
  PrivateTypeFilter,
  PromoteCustomerResponse,
  PromoteSupplierResponse,
} from '@/types/private-purchases'

function cpvParams(cpv: TenderCpvFilter | undefined): Record<string, string | boolean> {
  if (cpv === undefined) {
    return { select_all: true }
  }
  const params: Record<string, string | boolean> = { select_all: false }
  if (cpv.categories !== undefined && cpv.categories.length > 0) {
    params.cpv_categories = cpv.categories.join(',')
  }
  if (cpv.codes !== undefined && cpv.codes.length > 0) {
    params.cpv_codes = cpv.codes.join(',')
  }
  return params
}

export interface PrivateListParams {
  recordType?: PrivateTypeFilter
  bundesland?: string | null
  status?: PrivateOpportunityStatus | null
  search?: string
  cpv?: TenderCpvFilter | undefined
  limit?: number
  offset?: number
}

export async function fetchPrivatePurchases(
  params: PrivateListParams = {},
): Promise<PrivateListResponse> {
  const response = await api.get<PrivateListResponse>('/private-purchases', {
    params: {
      record_type: params.recordType ?? 'all',
      ...(params.bundesland ? { bundesland: params.bundesland } : {}),
      ...(params.status ? { status: params.status } : {}),
      ...(params.search ? { search: params.search } : {}),
      limit: params.limit ?? 100,
      offset: params.offset ?? 0,
      ...cpvParams(params.cpv),
    },
  })
  return response.data
}

export async function fetchPrivatePurchase(id: string): Promise<PrivateOpportunity> {
  const response = await api.get<PrivateOpportunity>(`/private-purchases/${encodeURIComponent(id)}`)
  return response.data
}

export interface PrivateDiscoveryInput {
  selectAll: boolean
  categories: string[]
  codes: string[]
  recordType: 'all' | 'private_rfp' | 'private_supplier' | 'corporate_buyer_portal'
  bundesland?: string | null
  keyword?: string | null
  maxResults?: number
}

export async function discoverPrivatePurchases(
  input: PrivateDiscoveryInput,
): Promise<PrivateDiscoveryResult> {
  const response = await api.post<PrivateDiscoveryResult>(
    '/private-purchases/discover',
    {
      select_all: input.selectAll,
      cpv_categories: input.categories,
      cpv_codes: input.codes,
      record_type: input.recordType,
      ...(input.bundesland ? { bundesland: input.bundesland } : {}),
      ...(input.keyword ? { keyword: input.keyword } : {}),
      ...(input.maxResults !== undefined ? { max_results: input.maxResults } : {}),
    },
    { timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS },
  )
  return response.data
}

export async function importPrivatePurchases(
  file: File,
): Promise<PrivateImportSummary> {
  const form = new FormData()
  form.append('file', file)
  const response = await api.post<PrivateImportSummary>('/private-purchases/import', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
  })
  return response.data
}

export async function promotePrivateCustomer(
  id: string,
): Promise<PromoteCustomerResponse> {
  const response = await api.post<PromoteCustomerResponse>(
    `/private-purchases/${encodeURIComponent(id)}/promote-customer`,
  )
  return response.data
}

export async function promotePrivateSupplier(
  id: string,
): Promise<PromoteSupplierResponse> {
  const response = await api.post<PromoteSupplierResponse>(
    `/private-purchases/${encodeURIComponent(id)}/promote-supplier`,
  )
  return response.data
}

export async function generatePrivateDraft(
  id: string,
  language: 'de' | 'de_en',
  saveToZoho = false,
): Promise<PrivateDraftResponse> {
  const response = await api.post<PrivateDraftResponse>(
    `/private-purchases/${encodeURIComponent(id)}/draft-outreach`,
    { language, save_to_zoho: saveToZoho },
  )
  return response.data
}

export async function savePrivateDraft(
  id: string,
  draft: PrivateOutreachDraft,
  saveToZoho = false,
): Promise<PrivateDraftResponse> {
  const response = await api.put<PrivateDraftResponse>(
    `/private-purchases/${encodeURIComponent(id)}/draft-outreach`,
    {
      recipient_email: draft.recipient_email || null,
      subject: draft.subject,
      body: draft.body,
      language: draft.language,
      status: draft.status === 'sent' ? 'pending_review' : draft.status,
      save_to_zoho: saveToZoho,
    },
  )
  return response.data
}

export async function updatePrivateStatus(
  id: string,
  status: PrivateOpportunityStatus,
): Promise<PrivateOpportunity> {
  const response = await api.patch<PrivateOpportunity>(
    `/private-purchases/${encodeURIComponent(id)}`,
    { status },
  )
  return response.data
}

export function privateExportParams(params: PrivateListParams): Record<string, string> {
  const cpv = cpvParams(params.cpv)
  return {
    record_type: params.recordType ?? 'all',
    ...(params.bundesland ? { bundesland: params.bundesland } : {}),
    ...(params.status ? { status: params.status } : {}),
    ...(params.search ? { search: params.search } : {}),
    ...(typeof cpv.cpv_categories === 'string' ? { cpv_categories: cpv.cpv_categories } : {}),
    ...(typeof cpv.cpv_codes === 'string' ? { cpv_codes: cpv.cpv_codes } : {}),
    select_all: String(cpv.select_all),
  }
}

export async function fetchPrivateSources(): Promise<PrivateSourceListResponse> {
  const response = await api.get<PrivateSourceListResponse>('/private-purchases/sources')
  return response.data
}

export interface PrivateSourceInput {
  url: string
  recordType: PrivateSource['record_type']
  name?: string | null
  categories?: string[]
  codes?: string[]
  bundesland?: string | null
  notes?: string | null
}

export async function createPrivateSource(input: PrivateSourceInput): Promise<PrivateSource> {
  const response = await api.post<PrivateSource>('/private-purchases/sources', {
    url: input.url,
    record_type: input.recordType,
    ...(input.name ? { name: input.name } : {}),
    cpv_categories: input.categories ?? [],
    cpv_codes: input.codes ?? [],
    ...(input.bundesland ? { bundesland: input.bundesland } : {}),
    ...(input.notes ? { notes: input.notes } : {}),
  })
  return response.data
}

export async function setPrivateSourceEnabled(
  id: string,
  enabled: boolean,
): Promise<PrivateSource> {
  const response = await api.patch<PrivateSource>(
    `/private-purchases/sources/${encodeURIComponent(id)}`,
    { enabled },
  )
  return response.data
}

export async function deletePrivateSource(id: string): Promise<void> {
  await api.delete(`/private-purchases/sources/${encodeURIComponent(id)}`)
}

export async function fetchPrivateSourcesNow(
  sourceIds: string[] = [],
): Promise<PrivateSourceFetchResult> {
  const response = await api.post<PrivateSourceFetchResult>(
    '/private-purchases/sources/fetch',
    { source_ids: sourceIds },
    { timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS },
  )
  return response.data
}
