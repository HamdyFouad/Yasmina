import { api } from '@/lib/api-client'
import { filenameFromDisposition, saveBlob } from '@/lib/download'
import type {
  CpvCategoryResponse,
  CreateManualTenderRequest,
  CreateManualTenderResponse,
  QualifyBatchResponse,
  QualifyTenderResponse,
  QualificationVerdict,
  TenderDetailResponse,
  TenderListResponse,
  TenderOwnerResponse,
  TenderStatus,
  TenderDocumentFetchResponse,
  TenderDocumentPreview,
  UploadTenderDocumentsResponse,
  UploadTenderResponse,
} from '@/types/domain'

export type TenderRecommendation = Lowercase<QualificationVerdict> | 'unscored'
export type TenderSort = 'newest' | 'fit_score_desc'
export type TenderReadiness = 'ready' | 'missing_documents' | 'missing_positions'

export interface TenderCpvFilter {
  categories?: string[]
  codes?: string[]
  selectAll?: boolean
}

function cpvParams(filter?: TenderCpvFilter): Record<string, string | boolean> {
  if (filter === undefined) {
    return {}
  }
  if (filter.selectAll === true) {
    return { select_all: true }
  }
  const params: Record<string, string | boolean> = { select_all: false }
  if (filter.categories !== undefined && filter.categories.length > 0) {
    params.cpv_categories = filter.categories.join(',')
  }
  if (filter.codes !== undefined && filter.codes.length > 0) {
    params.cpv_codes = filter.codes.join(',')
  }
  return params
}

export async function fetchCpvCategories(): Promise<CpvCategoryResponse> {
  const response = await api.get<CpvCategoryResponse>('/tenders/cpv-categories')
  return response.data
}

export async function fetchTenders(
  params: {
    limit?: number
    offset?: number
    status?: TenderStatus
    q?: string
    recommendation?: TenderRecommendation
    readiness?: TenderReadiness
    minScore?: number
    maxScore?: number
    hideHardBlockers?: boolean
    sortBy?: TenderSort
    cpv?: TenderCpvFilter
  } = {},
): Promise<TenderListResponse> {
  const response = await api.get<TenderListResponse>('/tenders', {
    params: {
      ...(params.limit !== undefined ? { limit: params.limit } : {}),
      ...(params.offset !== undefined ? { offset: params.offset } : {}),
      ...(params.status !== undefined ? { status: params.status } : {}),
      ...(params.q !== undefined ? { q: params.q } : {}),
      ...(params.recommendation !== undefined ? { recommendation: params.recommendation } : {}),
      ...(params.readiness !== undefined ? { readiness: params.readiness } : {}),
      ...(params.minScore !== undefined ? { min_score: params.minScore } : {}),
      ...(params.maxScore !== undefined ? { max_score: params.maxScore } : {}),
      ...(params.hideHardBlockers !== undefined
        ? { hide_hard_blockers: params.hideHardBlockers }
        : {}),
      ...(params.sortBy !== undefined ? { sort_by: params.sortBy } : {}),
      ...cpvParams(params.cpv),
    },
  })
  return response.data
}

export async function fetchTender(tenderId: string): Promise<TenderDetailResponse> {
  const response = await api.get<TenderDetailResponse>(`/tenders/${tenderId}`)
  return response.data
}

export async function downloadTenderDocument(
  tenderId: string,
  fallbackFilename: string,
): Promise<void> {
  const response = await api.get<Blob>(`/tenders/${tenderId}/document`, {
    responseType: 'blob',
  })
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    fallbackFilename || 'tender-document',
  )
  saveBlob(response.data, filename)
}

export async function fetchTenderDocumentPreview(
  tenderId: string,
  documentId: string,
): Promise<TenderDocumentPreview> {
  const response = await api.get<TenderDocumentPreview>(
    `/tenders/${tenderId}/documents/${documentId}/preview`,
  )
  return response.data
}

export async function fetchTenderDocumentBlob(
  tenderId: string,
  documentId: string,
): Promise<Blob> {
  const response = await api.get<Blob>(`/tenders/${tenderId}/documents/${documentId}/view`, {
    responseType: 'blob',
  })
  return response.data
}

export async function downloadTenderDocumentFile(
  tenderId: string,
  documentId: string,
  fallbackFilename: string,
): Promise<void> {
  const response = await api.get<Blob>(
    `/tenders/${tenderId}/documents/${documentId}/download`,
    { responseType: 'blob' },
  )
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    fallbackFilename || 'tender-document',
  )
  saveBlob(response.data, filename)
}

export async function downloadAllTenderDocuments(
  tenderId: string,
  fallbackFilename: string,
): Promise<void> {
  const response = await api.get<Blob>(`/tenders/${tenderId}/documents/download-all`, {
    responseType: 'blob',
  })
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    fallbackFilename || 'tender-documents.zip',
  )
  saveBlob(response.data, filename)
}

export async function fetchTenderDocuments(
  tenderId: string,
): Promise<TenderDocumentFetchResponse> {
  const response = await api.post<TenderDocumentFetchResponse>(
    `/tenders/${tenderId}/documents/fetch`,
  )
  return response.data
}

export async function uploadTender(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<UploadTenderResponse> {
  const form = new FormData()
  form.append('file', file)
  const response = await api.post<UploadTenderResponse>('/tenders/upload', form, {
    // The shared Axios instance defaults to application/json, which would make
    // Axios serialize FormData to JSON. A multipart type keeps it as FormData;
    // Axios then unsets it in the browser so the boundary is added correctly.
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: (event) => {
      if (onProgress !== undefined && event.total !== undefined && event.total > 0) {
        onProgress(Math.min(100, Math.round((event.loaded / event.total) * 100)))
      }
    },
  })
  return response.data
}

export async function createManualTender(
  payload: CreateManualTenderRequest,
): Promise<CreateManualTenderResponse> {
  const response = await api.post<CreateManualTenderResponse>('/tenders', payload)
  return response.data
}

export async function assignTenderOwner(
  tenderId: string,
  owner: string,
): Promise<TenderOwnerResponse> {
  const response = await api.patch<TenderOwnerResponse>(`/tenders/${tenderId}/owner`, {
    owner,
  })
  return response.data
}

export async function qualifyTender(
  tenderId: string,
  options: { force?: boolean; useLlm?: boolean | null } = {},
): Promise<QualifyTenderResponse> {
  const response = await api.post<QualifyTenderResponse>(`/tenders/${tenderId}/qualify`, {
    force: options.force ?? false,
    use_llm: options.useLlm ?? null,
  })
  return response.data
}

export async function qualifyTenderBatch(
  options: { force?: boolean; useLlm?: boolean | null; tenderIds?: string[] } = {},
): Promise<QualifyBatchResponse> {
  const response = await api.post<QualifyBatchResponse>('/tenders/qualify-batch', {
    force: options.force ?? false,
    use_llm: options.useLlm ?? null,
    ...(options.tenderIds !== undefined ? { tender_ids: options.tenderIds } : {}),
  })
  return response.data
}

export async function uploadTenderDocuments(
  tenderId: string,
  files: File[],
): Promise<UploadTenderDocumentsResponse> {
  const form = new FormData()
  for (const file of files) {
    form.append('files', file)
  }
  const response = await api.post<UploadTenderDocumentsResponse>(
    `/tenders/${tenderId}/documents`,
    form,
    { headers: { 'Content-Type': 'multipart/form-data' } },
  )
  return response.data
}
