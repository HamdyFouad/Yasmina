import { api } from '@/lib/api-client'
import type {
  CompanyProfile,
  CompanyProfileResponse,
  CompanyProfileUpdateResponse,
} from '@/types/domain'

export interface CompanyProfileInput {
  company_stage: CompanyProfile['company_stage']
  years_in_operation: number
  annual_revenue_eur: string | null
  max_contract_value_eur: string | null
  has_public_sector_references: boolean
  reference_count: number
  max_single_reference_eur: string | null
  certifications: string[]
  target_regions: string[]
  core_product_categories: string[]
  can_use_subcontractors_or_consortium: boolean
  capability_notes: string | null
}

export async function fetchCompanyProfile(): Promise<CompanyProfileResponse> {
  const response = await api.get<CompanyProfileResponse>('/company-profile')
  return response.data
}

export async function updateCompanyProfile(
  input: CompanyProfileInput,
): Promise<CompanyProfileUpdateResponse> {
  const response = await api.put<CompanyProfileUpdateResponse>('/company-profile', input)
  return response.data
}
