import { api } from '@/lib/api-client'
import { filenameFromDisposition, saveBlob } from '@/lib/download'
import type {
  ApprovalPolicy,
  ApproveOfferPayload,
  ApproveOfferResponse,
  CustomerOffer,
  CustomerOfferStatus,
  MatchResponse,
  OfferCreateRequest,
  OfferDetailResponse,
  OfferListResponse,
  OfferRejectRequest,
  OfferReviseRequest,
  OfferSendRequest,
  OfferStatusRequest,
  OfferUpdateRequest,
  PricingResponse,
  TenderWorkflowResponse,
} from '@/types/domain'

export async function fetchOffers(
  params: {
    limit?: number
    offset?: number
    status?: CustomerOfferStatus
    tenderId?: string
    owner?: string
  } = {},
): Promise<OfferListResponse> {
  const response = await api.get<OfferListResponse>('/offers', {
    params: {
      ...(params.limit !== undefined ? { limit: params.limit } : {}),
      ...(params.offset !== undefined ? { offset: params.offset } : {}),
      ...(params.status !== undefined ? { status: params.status } : {}),
      ...(params.tenderId !== undefined ? { tender_id: params.tenderId } : {}),
      ...(params.owner !== undefined ? { owner: params.owner } : {}),
    },
  })
  return response.data
}

export async function fetchOffer(offerId: string): Promise<OfferDetailResponse> {
  const response = await api.get<OfferDetailResponse>(`/offers/${offerId}`)
  return response.data
}

export async function approveOffer(payload: ApproveOfferPayload): Promise<ApproveOfferResponse> {
  const response = await api.post<ApproveOfferResponse>('/approvals/approve', payload)
  return response.data
}

export async function fetchApprovalPolicy(): Promise<ApprovalPolicy> {
  const response = await api.get<ApprovalPolicy>('/approvals/policy')
  return response.data
}

export async function matchTender(
  tenderId: string,
  limit = 5,
): Promise<MatchResponse> {
  const response = await api.post<MatchResponse>(`/tenders/${tenderId}/match`, { limit })
  return response.data
}

export async function priceTender(
  tenderId: string,
  payload: {
    supplier_quotes: Record<string, unknown>[]
    offer_request: Record<string, unknown>
  },
): Promise<PricingResponse> {
  const response = await api.post<PricingResponse>(`/tenders/${tenderId}/price`, payload)
  return response.data
}

export async function runTenderWorkflow(
  tenderId: string,
  payload: {
    supplier_quotes: Record<string, unknown>[]
    offer_request: Record<string, unknown>
  },
): Promise<TenderWorkflowResponse> {
  const response = await api.post<TenderWorkflowResponse>(
    `/tenders/${tenderId}/workflow`,
    payload,
  )
  return response.data
}

export async function downloadX84Bid(
  offerId: string,
  fallbackFilename: string,
  options: { existing?: boolean; readOnly?: boolean } = {},
): Promise<void> {
  const preferGet = options.existing === true || options.readOnly === true
  let response
  if (preferGet) {
    try {
      response = await api.get<Blob>(`/offers/${offerId}/x84`, {
        responseType: 'blob',
      })
    } catch (error) {
      const status =
        typeof error === 'object' && error !== null && 'response' in error
          ? (error as { response?: { status?: number } }).response?.status
          : undefined
      if (status !== 404 || options.readOnly === true) {
        throw error
      }
    }
  }
  if (response === undefined) {
    response = await api.post<Blob>(`/offers/${offerId}/x84`, null, {
      responseType: 'blob',
    })
  }
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    fallbackFilename || 'bid.x84',
  )
  saveBlob(response.data, filename)
}

export async function createOffer(payload: OfferCreateRequest): Promise<OfferDetailResponse> {
  const response = await api.post<OfferDetailResponse>('/offers', payload)
  return response.data
}

export async function reviseOffer(
  offerId: string,
  payload: OfferReviseRequest = {},
): Promise<OfferDetailResponse> {
  const response = await api.post<OfferDetailResponse>(
    `/offers/${encodeURIComponent(offerId)}/revise`,
    payload,
  )
  return response.data
}

export async function rejectPendingOffer(
  offerId: string,
  payload: OfferRejectRequest,
): Promise<OfferDetailResponse> {
  const response = await api.post<OfferDetailResponse>(
    `/offers/${encodeURIComponent(offerId)}/reject`,
    payload,
  )
  return response.data
}

export async function submitOffer(offerId: string): Promise<OfferDetailResponse> {
  const response = await api.post<OfferDetailResponse>(
    `/offers/${encodeURIComponent(offerId)}/submit`,
  )
  return response.data
}

export async function downloadOfferXlsx(
  offerId: string,
  fallbackFilename: string,
): Promise<void> {
  const response = await api.get<Blob>(`/offers/${encodeURIComponent(offerId)}/xlsx`, {
    responseType: 'blob',
  })
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    fallbackFilename || 'Leistungsverzeichnis.xlsx',
  )
  saveBlob(response.data, filename)
}

export async function updateDraftOffer(
  offerId: string,
  payload: OfferUpdateRequest,
): Promise<OfferDetailResponse> {
  const response = await api.patch<OfferDetailResponse>(`/offers/${offerId}`, payload)
  return response.data
}

export async function deleteDraftOffer(offerId: string): Promise<void> {
  await api.delete(`/offers/${offerId}`)
}

export async function downloadOfferPdf(
  offerId: string,
  fallbackFilename: string,
): Promise<void> {
  const response = await api.get<Blob>(`/offers/${offerId}/pdf`, {
    responseType: 'blob',
  })
  const filename = filenameFromDisposition(
    response.headers['content-disposition'],
    fallbackFilename || 'Angebot.pdf',
  )
  saveBlob(response.data, filename)
}

export async function sendOffer(
  offerId: string,
  payload: OfferSendRequest,
): Promise<{ offer: CustomerOffer; transport: string; channel: string | null; recipient: string | null }> {
  const response = await api.post<{
    offer: CustomerOffer
    transport: string
    channel: string | null
    recipient: string | null
  }>(`/offers/${offerId}/send`, payload)
  return response.data
}

export async function changeOfferStatus(
  offerId: string,
  payload: OfferStatusRequest,
): Promise<OfferDetailResponse & { tender_status: string | null }> {
  const response = await api.post<OfferDetailResponse & { tender_status: string | null }>(
    `/offers/${offerId}/status`,
    payload,
  )
  return response.data
}
