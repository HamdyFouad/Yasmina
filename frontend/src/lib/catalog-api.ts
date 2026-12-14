import { api } from '@/lib/api-client'
import type {
  CatalogArticle,
  CatalogArticleCreateRequest,
  CatalogArticleListResponse,
  CatalogImportResponse,
  CatalogOverride,
  CatalogOverrideListResponse,
  CatalogOverrideRequest,
} from '@/types/domain'

/** Fields the backend allows operators to pin against future catalogue imports. */
export const CATALOG_OVERRIDE_FIELDS = [
  'description',
  'material',
  'color',
  'glove_size',
  'unit',
  'unit_price_net',
  'pack_size',
  'attributes',
  'embedding',
  'embedding_model',
] as const

export type CatalogOverrideField = (typeof CATALOG_OVERRIDE_FIELDS)[number]

export async function fetchCatalogOverrides(params: {
  supplier?: string
  articleNumber?: string
  limit?: number
  offset?: number
} = {}): Promise<CatalogOverrideListResponse> {
  const response = await api.get<CatalogOverrideListResponse>('/admin/catalog/overrides', {
    params: {
      ...(params.supplier ? { supplier: params.supplier } : {}),
      ...(params.articleNumber ? { article_number: params.articleNumber } : {}),
      ...(params.limit !== undefined ? { limit: params.limit } : {}),
      ...(params.offset !== undefined ? { offset: params.offset } : {}),
    },
  })
  return response.data
}

export async function updateCatalogOverrides(
  payload: CatalogOverrideRequest,
): Promise<CatalogOverride> {
  const response = await api.post<{ override: CatalogOverride }>(
    '/admin/catalog/overrides',
    payload,
  )
  return response.data.override
}

export async function fetchCatalogArticles(params: {
  supplier?: string
  q?: string
  limit?: number
  offset?: number
} = {}): Promise<CatalogArticleListResponse> {
  const response = await api.get<CatalogArticleListResponse>('/admin/catalog/articles', {
    params: {
      ...(params.supplier ? { supplier: params.supplier } : {}),
      ...(params.q ? { q: params.q } : {}),
      ...(params.limit !== undefined ? { limit: params.limit } : {}),
      ...(params.offset !== undefined ? { offset: params.offset } : {}),
    },
  })
  return response.data
}

export async function createCatalogArticle(
  payload: CatalogArticleCreateRequest,
): Promise<CatalogArticle> {
  const response = await api.post<{ article: CatalogArticle }>(
    '/admin/catalog/articles',
    payload,
  )
  return response.data.article
}

export async function importCatalog(
  file: File,
  ignoreManualOverrides = false,
): Promise<CatalogImportResponse> {
  const form = new FormData()
  form.append('file', file)
  const response = await api.post<CatalogImportResponse>('/admin/catalog/import', form, {
    params: ignoreManualOverrides ? { ignore_manual_overrides: true } : {},
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return response.data
}
