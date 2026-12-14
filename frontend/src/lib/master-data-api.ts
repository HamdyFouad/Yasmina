import { api } from '@/lib/api-client'
import { filenameFromDisposition, saveBlob } from '@/lib/download'
import type {
  Customer,
  CustomersResponse,
  Supplier,
  SupplierContact,
  SuppliersResponse,
} from '@/types/domain'

export interface SupplierContactPayload {
  id?: string
  name: string
  role?: string | null
  email?: string | null
  phone?: string | null
  is_primary: boolean
}

export type SupplierRelationshipType = 'subcontracting_partner' | 'supplier' | 'competitor'

export interface SupplierPayload {
  name: string
  legal_name?: string | null
  email?: string | null
  phone?: string | null
  website?: string | null
  product_categories: string[]
  street?: string | null
  postal_code?: string | null
  city?: string | null
  country_code: string
  payment_terms?: string | null
  delivery_days?: number | null
  notes?: string | null
  relationship_type?: SupplierRelationshipType | null
  is_active: boolean
  contacts: SupplierContactPayload[]
}

export interface CustomerPayload {
  name: string
  legal_name?: string | null
  street: string
  postal_code: string
  city: string
  country_code: string
  vat_id?: string | null
  leitweg_id?: string | null
  payment_terms?: string | null
  contact_name?: string | null
  contact_email?: string | null
  phone?: string | null
  notes?: string | null
  is_active: boolean
}

export interface SupplierCountryFacet {
  country_code: string
  count: number
}

export interface SupplierCategoryFacet {
  category: string
  count: number
}

export interface SupplierFacets {
  countries: SupplierCountryFacet[]
  categories: SupplierCategoryFacet[]
}

export async function fetchSuppliers(
  params: {
    active?: boolean
    search?: string
    countryCode?: string
    categories?: string[]
    city?: string
    limit?: number
    offset?: number
  } = {},
): Promise<SuppliersResponse> {
  const categoryParam = params.categories?.filter((category) => category.length > 0).join(',')
  const response = await api.get<SuppliersResponse>('/suppliers', {
    params: {
      ...(params.active !== undefined ? { active: params.active } : {}),
      ...(params.search ? { search: params.search } : {}),
      ...(params.countryCode ? { country_code: params.countryCode } : {}),
      ...(categoryParam ? { category: categoryParam } : {}),
      ...(params.city ? { city: params.city } : {}),
      limit: params.limit ?? 50,
      offset: params.offset ?? 0,
    },
  })
  return response.data
}

export async function fetchSupplierFacets(): Promise<SupplierFacets> {
  const response = await api.get<SupplierFacets>('/suppliers/facets')
  return response.data
}

export async function fetchSupplier(supplierId: string): Promise<Supplier> {
  const response = await api.get<{ supplier: Supplier }>(
    `/suppliers/${encodeURIComponent(supplierId)}`,
  )
  return response.data.supplier
}

export async function createSupplier(payload: SupplierPayload): Promise<Supplier> {
  const response = await api.post<{ supplier: Supplier }>('/suppliers', payload)
  return response.data.supplier
}

export interface SupplierImportResult {
  imported: number
  suppliers: Supplier[]
}

export async function downloadSupplierTemplate(): Promise<void> {
  const response = await api.get<Blob>('/suppliers/import/template', {
    responseType: 'blob',
  })
  saveBlob(
    response.data,
    filenameFromDisposition(
      response.headers['content-disposition'],
      'yasmina-supplier-import-template.xlsx',
    ),
  )
}

export async function importSuppliers(file: File): Promise<SupplierImportResult> {
  const form = new FormData()
  form.append('file', file)
  const response = await api.post<SupplierImportResult>('/suppliers/import', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return response.data
}

export async function updateSupplier(
  supplierId: string,
  payload: SupplierPayload,
): Promise<Supplier> {
  const response = await api.put<{ supplier: Supplier }>(
    `/suppliers/${encodeURIComponent(supplierId)}`,
    payload,
  )
  return response.data.supplier
}

export async function deactivateSupplier(supplierId: string): Promise<Supplier> {
  const response = await api.delete<{ supplier: Supplier }>(
    `/suppliers/${encodeURIComponent(supplierId)}`,
  )
  return response.data.supplier
}

export async function fetchCustomers(
  params: { active?: boolean; search?: string; limit?: number; offset?: number } = {},
): Promise<CustomersResponse> {
  const response = await api.get<CustomersResponse>('/customers', {
    params: {
      ...(params.active !== undefined ? { active: params.active } : {}),
      ...(params.search ? { search: params.search } : {}),
      limit: params.limit ?? 50,
      offset: params.offset ?? 0,
    },
  })
  return response.data
}

export async function fetchCustomer(customerId: string): Promise<Customer> {
  const response = await api.get<{ customer: Customer }>(
    `/customers/${encodeURIComponent(customerId)}`,
  )
  return response.data.customer
}

export async function createCustomer(payload: CustomerPayload): Promise<Customer> {
  const response = await api.post<{ customer: Customer }>('/customers', payload)
  return response.data.customer
}

export async function updateCustomer(
  customerId: string,
  payload: CustomerPayload,
): Promise<Customer> {
  const response = await api.put<{ customer: Customer }>(
    `/customers/${encodeURIComponent(customerId)}`,
    payload,
  )
  return response.data.customer
}

export async function deactivateCustomer(customerId: string): Promise<Customer> {
  const response = await api.delete<{ customer: Customer }>(
    `/customers/${encodeURIComponent(customerId)}`,
  )
  return response.data.customer
}

export function toSupplierPayload(supplier: Supplier): SupplierPayload {
  return {
    name: supplier.name,
    legal_name: supplier.legal_name,
    email: supplier.email,
    phone: supplier.phone,
    website: supplier.website,
    product_categories: supplier.product_categories,
    street: supplier.street,
    postal_code: supplier.postal_code,
    city: supplier.city,
    country_code: supplier.country_code,
    payment_terms: supplier.payment_terms,
    delivery_days: supplier.delivery_days,
    notes: supplier.notes,
    is_active: supplier.is_active,
    contacts: supplier.contacts.map((contact: SupplierContact) => ({
      id: contact.id,
      name: contact.name,
      role: contact.role,
      email: contact.email,
      phone: contact.phone,
      is_primary: contact.is_primary,
    })),
  }
}
