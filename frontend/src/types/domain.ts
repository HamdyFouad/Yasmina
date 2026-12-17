/**
 * Strict domain types mirroring the Pydantic schemas and API serializers.
 * Decimal values are serialized as strings by `model_dump(mode="json")` and by
 * `StoredInvoice.as_dict()`, so money fields are typed as `string`.
 */

export type Currency = 'EUR' | 'USD' | 'CHF'

export type TenderStatus =
  | 'DRAFT'
  | 'PUBLISHED'
  | 'CLOSED'
  | 'IN_EVALUATION'
  | 'AWARDED'
  | 'CANCELLED'
  | 'ARCHIVED'

export type ProcurementProcedure =
  | 'OPEN_PROCEDURE'
  | 'RESTRICTED_PROCEDURE'
  | 'NEGOTIATED_PROCEDURE'
  | 'COMPETITIVE_DIALOGUE'
  | 'DIRECT_AWARD'

export type TenderSourceFormat =
  | 'GAEB_X83'
  | 'GAEB_D83'
  | 'GAEB_X84'
  | 'PDF_DOCLING'
  | 'PORTAL'
  | 'API'
  | 'MANUAL'

export type UnitOfMeasure =
  | 'STUECK'
  | 'PACK'
  | 'KARTON'
  | 'PALETTE'
  | 'ROLLE'
  | 'KILOGRAMM'
  | 'LITER'
  | 'METER'
  | 'QUADRATMETER'
  | 'NOT_APPLICABLE'

export type GloveSize = 'XS' | 'S' | 'M' | 'L' | 'XL' | 'XXL' | 'NOT_APPLICABLE'

export type MaterialType =
  | 'NITRILE'
  | 'LATEX'
  | 'VINYL'
  | 'NEOPRENE'
  | 'BUTYL'
  | 'PVC'
  | 'POLYETHYLENE'
  | 'POLYPROPYLENE'
  | 'PAPER'
  | 'RECYCLED_PAPER'
  | 'COTTON'
  | 'MICROFIBER'
  | 'MIXED'
  | 'NOT_APPLICABLE'

export type StandardizedColor =
  | 'BLUE'
  | 'BLACK'
  | 'YELLOW'
  | 'RED'
  | 'GREEN'
  | 'GREY'
  | 'BROWN'
  | 'ORANGE'
  | 'PINK'
  | 'PURPLE'
  | 'WHITE'
  | 'TRANSPARENT'
  | 'CLEAR'
  | 'NATURAL'
  | 'PRINTED_MULTICOLOR'
  | 'UNKNOWN'

export type InvoiceStatus =
  | 'DRAFT'
  | 'ISSUED'
  | 'PARTIALLY_PAID'
  | 'PAID'
  | 'OVERDUE'
  | 'PARTIALLY_CREDITED'
  | 'CREDITED'
  | 'CANCELLED'

export type CustomerOfferStatus =
  | 'DRAFT'
  | 'PENDING_APPROVAL'
  | 'APPROVED'
  | 'REJECTED'
  | 'SENT'
  | 'ACCEPTED'
  | 'EXPIRED'

export interface TenderItem {
  id: string
  tender_id: string | null
  position_number: string
  lot: string | null
  short_text: string
  long_text: string | null
  quantity: string
  unit: UnitOfMeasure
  glove_size: GloveSize
  material: MaterialType | null
  color: StandardizedColor | null
  thickness_mm: string | null
  dimensions: string | null
  pack_size: number | null
  packs_per_carton: number | null
  packaging_description: string | null
  delivery_location: string | null
  requested_delivery_date: string | null
  cpv_code: string | null
  is_alternative_allowed: boolean
  notes: string | null
  source_reference: string | null
  attributes: Record<string, unknown>
}

export interface Tender {
  id: string
  tender_number: string
  title: string
  description: string | null
  client_name: string
  client_contact_email: string | null
  procedure: ProcurementProcedure
  source_format: TenderSourceFormat
  source_reference: string | null
  documents_url?: string | null
  portal_url?: string | null
  source_url?: string | null
  owner: string | null
  cpv_codes: string[]
  publication_date: string | null
  published_at?: string | null
  questions_deadline_at?: string | null
  bid_opening_at?: string | null
  contract_start_at?: string | null
  contract_end_at?: string | null
  submission_deadline: string
  currency: Currency
  status: TenderStatus
  vat_rate: string
  items: TenderItem[]
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
  document_access_status?: DocumentAccessStatus
  document_access_reason?: string | null
  document_count?: number
  documents?: TenderDocumentRecord[]
  qualification?: TenderQualification | null
}

export interface CpvCodeEntry {
  code: string
  base: string
  label_de: string
  label_en: string
  label_ar: string
}

export interface CpvCategory {
  slug: string
  label_de: string
  label_en: string
  label_ar: string
  code_count: number
  prefixes: string[]
  codes: CpvCodeEntry[]
}

export interface CpvCategoryResponse {
  categories: CpvCategory[]
  total_codes: number
  default_select_all: boolean
}

export type CompanyStage = 'startup' | 'growing' | 'established'

export type DocumentAccessStatus =
  | 'not_checked'
  | 'downloaded'
  | 'portal_login_required'
  | 'no_attachments'
  | 'manual_uploaded'
  | 'error'

export type DocumentSource = 'portal_auto' | 'manual_upload' | 'zip_extracted'

export type DocumentGroup = 'announcement' | 'further_documents'

export type DocumentClamAVStatus = 'clean' | 'quarantined' | 'skipped_dev'

export type DocumentExtractionStatus = 'pending' | 'extracted' | 'unsupported' | 'failed'

export type QualificationVerdict = 'RECOMMENDED' | 'CONSIDER' | 'SKIP' | 'NEEDS_DOCUMENTS'

export type QualificationAnalysisMode = 'deepseek_llm' | 'heuristic_fallback'

export interface QualificationFinding {
  code: string
  label: string
  detail: string
  evidence: string | null
  severity?: 'hard' | 'soft'
}

export interface TenderQualification {
  id: string
  tender_id: string
  profile_version: number
  documents_hash: string
  fit_score: number
  verdict: QualificationVerdict
  hard_blockers: QualificationFinding[]
  soft_risks: QualificationFinding[]
  strengths: QualificationFinding[]
  extracted_requirements: Record<string, unknown>
  matched_supplier_count: number
  summary: string
  analysis_mode: QualificationAnalysisMode
  evaluated_at: string
}

export interface TenderDocumentRecord {
  id: string
  tender_id: string
  parent_document_id: string | null
  filename: string
  mime_type: string
  byte_size: number
  sha256: string
  source: DocumentSource
  document_group: DocumentGroup
  relative_path: string | null
  clamav_status: DocumentClamAVStatus
  extraction_status: DocumentExtractionStatus
  extraction_metadata: Record<string, unknown>
  extraction_error: string | null
  has_extracted_text: boolean
  created_at: string | null
}

export interface TenderDocumentPreview {
  document: TenderDocumentRecord
  kind: 'pdf' | 'image' | 'text' | 'binary'
  filename: string
  mime_type: string
  text: string | null
  text_truncated: boolean
  inline_path: string
  download_path: string
}

export interface CompanyProfile {
  id: string
  version: number
  company_stage: CompanyStage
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
  updated_at: string
  updated_by: string | null
}

export interface CompanyProfileResponse {
  profile: CompanyProfile
  supplier_category_counts: Record<string, number>
}

export interface CompanyProfileUpdateResponse {
  profile: CompanyProfile
  invalidated_qualifications: boolean
}

export interface QualifyTenderResponse {
  tender_id: string
  created: boolean
  qualification: TenderQualification
}

export interface QualifyBatchResponse {
  evaluated: number
  created: number
  updated: number
  skipped: number
  errors: { tender_id: string; error: string }[]
  results: {
    tender_id: string
    created: boolean
    cached: boolean
    qualification: TenderQualification
  }[]
}

export interface UploadTenderDocumentsResponse {
  tender_id: string
  uploaded: TenderDocumentRecord[]
  errors: { filename: string; error: string }[]
  document_access_status: DocumentAccessStatus
  documents: TenderDocumentRecord[]
}

export interface TenderDocumentFetchResponse {
  tender_id: string
  documents_url: string | null
  documents_fetched: number
  documents_skipped: number
  login_required: boolean
  milestones_filled: number
  errors: string[]
  qualification: TenderQualification | null
}

export type MarginMode = 'markup' | 'gross'

export interface CustomerOfferLine {
  id: string
  offer_id: string | null
  position_number: string
  description: string
  tender_item_id: string | null
  supplier_quote_line_id: string | null
  quantity: string
  unit: UnitOfMeasure
  cost_unit_price_net: string
  margin_rate: string
  margin_mode?: MarginMode
  discount_rate?: string
  unit_price_net: string
  total_net: string
  vat_rate: string
}

export interface OfferLinePreview {
  position_number: string
  description: string
  tender_item_id: string
  supplier_quote_line_id: string
  requested_quantity: string
  billed_quantity: string
  applied_tier_quantity: string | null
  cost_unit_price_net: string
  unit_price_net: string
  total_net?: string
  moq: string | null
  pack_size: number | null
  margin_mode: MarginMode
  discount_rate: string
}

export interface CustomerOffer {
  id: string
  offer_number: string
  version: number
  parent_offer_id: string | null
  customer_name: string
  customer_contact_email: string | null
  customer_reference: string | null
  tender_id: string | null
  supplier_id: string | null
  supplier_name: string | null
  supplier_email: string | null
  source_email_id: string | null
  source_email_subject: string | null
  status: CustomerOfferStatus
  currency: Currency
  lines: CustomerOfferLine[]
  margin_rate: string
  total_net: string
  vat_rate: string
  total_vat: string
  total_gross: string
  valid_until: string
  payment_terms: string | null
  delivery_terms: string | null
  ed25519_approval_signature: string | null
  approval_payload_hash: string | null
  approved_by: string | null
  approved_at: string | null
  self_approved: boolean
  rejection_reason?: string | null
  rejected_by?: string | null
  rejected_at?: string | null
  owner: string | null
  erpnext_quotation_name: string | null
  invoice_artifacts: Record<string, unknown>
  active_invoice_id?: string | null
  active_invoice_number?: string | null
  active_invoice_status?: string | null
  gaeb_export_path: string | null
  notes: string | null
  created_at: string
  updated_at: string
}

export interface InvoiceVatSplit {
  rate: string
  taxable_amount: string
  tax_amount: string
}

export interface InvoiceLine {
  line_id: number
  name: string
  quantity: string
  unit: UnitOfMeasure
  unit_price: string
  line_total: string
  vat_rate: string
}

export interface Invoice {
  id: string
  offer_id: string | null
  owner?: string | null
  invoice_number: string
  issue_date: string
  due_date: string
  status: InvoiceStatus
  currency: Currency
  total_net: string
  total_vat: string
  total_gross: string
  paid_amount: string
  credited_amount: string
  paid_at: string | null
  credit_note_number: string | null
  dunning_level: number
  dunning_last_sent_at: string | null
  buyer_email: string | null
  vat_breakdown: InvoiceVatSplit[]
  lines: InvoiceLine[]
  artifacts: Record<string, unknown>
}

export interface InvoiceStandaloneLineRequest {
  description: string
  quantity: string
  unit: UnitOfMeasure
  unit_price_net: string
  vat_rate: string
}

export interface InvoiceCreateRequest {
  buyer: InvoiceBuyerPayload
  buyer_reference?: string | null
  due_date: string
  delivery_date?: string | null
  issue_date?: string | null
  iban?: string | null
  payment_terms?: string | null
  offer_id?: string | null
  buyer_name?: string | null
  order_reference?: string | null
  currency?: Currency
  lines?: InvoiceStandaloneLineRequest[]
}

export interface InvoiceCreateResponse {
  invoice: Invoice
  artifacts: Record<string, unknown>
  events: InvoiceEvent[]
}

export interface EligibleInvoiceOffer {
  id: string
  offer_number: string
  customer_name: string
  customer_contact_email: string | null
  status: CustomerOfferStatus
  currency: Currency
  total_net: string
  total_vat: string
  total_gross: string
  valid_until: string
}

export interface EligibleInvoiceOffersResponse {
  offers: EligibleInvoiceOffer[]
  count: number
}

export interface InvoiceDunningRunRequest {
  dry_run: boolean
}

export interface InvoiceDunningRunResponse {
  sent: Array<{
    invoice_id: string
    invoice_number: string
    level: number
    recipient: string
    amount_due: string
    days_overdue: number
  }>
  sent_count: number
  candidates: number
  skipped: number
  dry_run: boolean
}

export interface ApprovalPolicy {
  allow_self_approval: boolean
  approval_signature_required: boolean
  signing_configured: boolean
}

export interface InvoiceListResponse {
  invoices: Invoice[]
  count: number
  limit: number
  offset: number
}

export interface InvoiceSellerProfile {
  complete: boolean
  missing_fields: string[]
  required_fields: string[]
  company_name: string
  street: string | null
  postal_code: string | null
  city: string | null
  country_code: string
  email: string | null
  phone: string | null
  vat_id: string | null
  message: string | null
}

export type InvoiceDocumentFormat = 'zugferd' | 'xrechnung'

export interface TenderDocument {
  filename: string | null
  available: boolean
}

export interface TenderListResponse {
  tenders: Tender[]
  count: number
  limit: number
  offset: number
}

export interface TenderDetailResponse {
  tender: Tender
  document: TenderDocument
}

export interface UploadTenderResponse {
  tender_id: string
  tender: Tender
  object_name: string
  warnings: string[]
}

export interface TenderOwnerResponse {
  tender: Tender
}

export interface ManualTenderPositionInput {
  pos_nr: string
  short_text: string
  long_text?: string | null
  quantity: string | number
  unit: string
  cpv_code?: string | null
}

export interface CreateManualTenderRequest {
  title: string
  description?: string | null
  buyer_name: string
  buyer_email?: string | null
  tender_number?: string | null
  source_portal?: 'MANUAL' | 'PRIVATE_SECTOR'
  deadline_at?: string | null
  cpv_codes?: string[]
  bundesland?: string | null
  owner_id?: string | null
  vat_rate?: string
  currency?: Currency
  positions: ManualTenderPositionInput[]
}

export interface CreateManualTenderResponse {
  tender_id: string
  tender: Tender
}

export interface TenderWorkflowResponse {
  status: string
  offer: CustomerOffer | null
  triage: Record<string, unknown> | null
  errors: string[]
  warnings: string[]
  line_previews?: OfferLinePreview[]
  exported_path: string | null
}

export type SupplierQuoteSource = 'DASHBOARD' | 'EMAIL' | 'N8N'

export type SupplierQuoteStatus =
  | 'RECEIVED'
  | 'NORMALIZED'
  | 'VALIDATED'
  | 'ACCEPTED'
  | 'REJECTED'
  | 'EXPIRED'

export interface SupplierQuoteTier {
  min_quantity: string
  unit_price_net: string
}

export interface SupplierQuoteLine {
  id: string
  supplier_quote_id: string | null
  line_number: number
  description: string
  tender_item_id: string | null
  material: MaterialType | null
  color: StandardizedColor | null
  glove_size: GloveSize
  quantity: string
  unit: UnitOfMeasure
  unit_price_net: string
  moq: string | null
  tiers: SupplierQuoteTier[]
  pack_size: number | null
  gtin: string | null
  delivery_days: number | null
  notes: string | null
  attributes: Record<string, unknown>
  is_accepted: boolean
  accepted_at: string | null
}

export interface SupplierQuote {
  id: string
  supplier_id: string | null
  supplier_name: string
  supplier_contact_email: string | null
  quote_reference: string
  tender_id: string | null
  status: SupplierQuoteStatus
  currency: Currency
  valid_until: string | null
  payment_terms: string | null
  incoterms: string | null
  delivery_days: number | null
  notes: string | null
  lines: SupplierQuoteLine[]
  total_net: string | null
  accepted_at: string | null
  accepted_by: string | null
  source_document: string | null
  raw_extraction: Record<string, unknown>
  created_at: string
  updated_at: string
  source: SupplierQuoteSource
  line_count: number
}

export interface SupplierQuoteListResponse {
  quotes: SupplierQuote[]
  count: number
  limit: number
  offset: number
}

export interface SupplierQuoteResponse {
  quote: SupplierQuote
}

export type PurchaseOrderStatus =
  | 'DRAFT'
  | 'SENT'
  | 'CONFIRMED'
  | 'PARTIALLY_DELIVERED'
  | 'DELIVERED'
  | 'CANCELLED'

export type SupplierInvoiceStatus =
  | 'PENDING'
  | 'MATCHED'
  | 'EXCEPTION'
  | 'APPROVED'
  | 'REJECTED'

export interface PurchaseOrderLine {
  id: string
  purchase_order_id: string
  supplier_quote_line_id: string
  line_number: number
  description: string
  tender_item_id: string | null
  quantity: string
  unit: UnitOfMeasure
  unit_price_net: string
  total_net: string
  received_quantity: string
}

export interface PurchaseOrder {
  id: string
  po_number: string
  supplier_id: string
  supplier_name: string
  supplier_contact_email: string | null
  tender_id: string | null
  supplier_quote_id: string | null
  customer_offer_id: string | null
  status: PurchaseOrderStatus
  currency: Currency
  order_date: string
  expected_delivery_date: string | null
  sent_at: string | null
  confirmed_at: string | null
  delivered_at: string | null
  cancelled_at: string | null
  total_net: string
  notes: string | null
  requested_by: string
  lines: PurchaseOrderLine[]
  created_at: string
  updated_at: string
}

export interface PurchaseOrdersResponse {
  purchase_orders: PurchaseOrder[]
  count: number
  limit: number
  offset: number
}

export interface PurchaseOrderResponse {
  purchase_order: PurchaseOrder
}

export interface PurchaseOrderCreateRequest {
  supplier_quote_id: string
  customer_offer_id?: string | null
  expected_delivery_date?: string | null
  notes?: string | null
}

export interface PurchaseOrderSendRequest {
  transport: 'email' | 'external'
  channel?: 'auto' | 'zoho' | 'smtp'
  to_email?: string | null
  cc_emails?: string[]
  subject?: string | null
  message?: string | null
}

export interface PurchaseOrderSendResponse {
  purchase_order: PurchaseOrder
  transport: 'email' | 'external'
  channel: string | null
  recipient: string | null
}

export interface GoodsReceiptLineRequest {
  purchase_order_line_id: string
  received_quantity: string
}

export interface GoodsReceiptRequest {
  lines: GoodsReceiptLineRequest[]
  delivery_date?: string | null
  note?: string | null
}

export interface SupplierInvoiceResolutionRequest {
  note: string
}

export interface SupplierInvoiceLine {
  id: string
  supplier_invoice_id: string
  purchase_order_line_id: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  unit_price_net: string
  total_net: string
}

export interface SupplierInvoice {
  id: string
  purchase_order_id: string
  po_number: string
  supplier_id: string
  supplier_name: string
  invoice_number: string
  invoice_date: string
  delivery_date: string | null
  due_date: string | null
  currency: Currency
  total_net: string
  total_vat: string
  total_gross: string
  status: SupplierInvoiceStatus
  exception_codes: string[]
  variance_net: string
  match_details: Record<string, unknown>
  matched_at: string | null
  notes: string | null
  received_by: string
  lines: SupplierInvoiceLine[]
  created_at: string
  updated_at: string
}

export interface SupplierInvoicesResponse {
  supplier_invoices: SupplierInvoice[]
  count: number
  limit: number
  offset: number
}

export interface SupplierInvoiceResponse {
  supplier_invoice: SupplierInvoice
}

export interface SupplierInvoiceLineRequest {
  purchase_order_line_id: string
  quantity: string
  unit_price_net: string
  description?: string | null
}

export interface SupplierInvoiceRequest {
  purchase_order_id: string
  invoice_number: string
  invoice_date: string
  delivery_date?: string | null
  due_date?: string | null
  total_net: string
  vat_rate?: string
  notes?: string | null
  lines: SupplierInvoiceLineRequest[]
}

export interface MarginSummary {
  offer_id: string
  offer_number: string
  customer_name: string
  currency: Currency
  quoted_revenue_net: string
  quoted_cost_net: string
  quoted_margin_net: string
  quoted_margin_rate: string | null
  actual_cost_net: string
  actual_margin_net: string | null
  actual_margin_rate: string | null
  margin_variance_net: string | null
  margin_variance_rate: string | null
  invoice_count: number
  purchase_order_count: number
  exception_count: number
  exception_codes: string[]
  coverage_rate: string | null
}

export interface MarginSummariesResponse {
  margins: MarginSummary[]
  count: number
  limit: number
  offset: number
}

export interface MarginSummaryResponse {
  margin: MarginSummary
}

export interface AcceptedSupplierQuotesResponse {
  quotes: SupplierQuote[]
  count: number
}

export interface ProcurementHealth {
  purchase_orders: number
  exceptions: number
  today: string
}

export interface PipelineStage {
  status: string
  count: number
  total_net: string
}

export interface WinLoss {
  won_count: number
  lost_count: number
  won_value: string
  lost_value: string
  win_rate: string | null
}

export interface ConversionMetrics {
  total_tenders: number
  tenders_with_offers: number
  tenders_with_accepted_offers: number
  offer_conversion_rate: string | null
  tender_coverage_rate: string | null
  tender_win_rate: string | null
}

export interface ReportingSummary {
  kpis: {
    tenders: number
    offers: number
    pipeline_value: string
    won_offers: number
    win_rate: string | null
    gross_invoiced: string
    outstanding: string
    overdue_amount: string
    currency: Currency
  }
  pipeline: PipelineStage[]
  win_loss: WinLoss
  conversion: ConversionMetrics
}

export interface MarginBreakdown {
  dimension: 'customer' | 'tender' | 'supplier'
  label: string
  offer_count: number
  revenue_net: string
  cost_net: string
  margin_net: string
  margin_rate: string | null
}

export interface ActualVsQuotedMargin {
  offer_count: number
  realized_offer_count: number
  quoted_revenue_net: string
  quoted_cost_net: string
  quoted_margin_net: string
  quoted_margin_rate: string | null
  actual_cost_net: string
  actual_margin_net: string | null
  actual_margin_rate: string | null
  margin_variance_net: string | null
  margin_variance_rate: string | null
  invoice_count: number
  exception_count: number
  currency: Currency
}

export interface ReportingMarginsResponse {
  customers: MarginBreakdown[]
  tenders: MarginBreakdown[]
  suppliers: MarginBreakdown[]
  actual_vs_quoted?: ActualVsQuotedMargin | null
}

export interface AgingBucket {
  label: string
  invoice_count: number
  total_gross: string
  paid_amount: string
  outstanding: string
}

export interface AgingReport {
  buckets: AgingBucket[]
  invoice_count: number
  paid_total: string
  overdue_total: string
  outstanding_total: string
  currency: Currency
}

export interface NotificationAlert {
  id: string
  severity: 'critical' | 'warning' | 'info'
  title: string
  message: string
  count: number
  href: string
}

export interface NotificationsResponse {
  alerts: NotificationAlert[]
  count: number
  total_count?: number
}

export interface AuditLogEntry {
  id: number
  occurred_at: string
  event_type: string
  actor: string
  entity_type: string
  entity_id: string
  payload: Record<string, unknown>
  prev_hash: string | null
  entry_hash: string
  signature: string | null
}

export interface AuditLogsResponse {
  logs: AuditLogEntry[]
  count: number
  limit: number
  offset: number
}

export interface AuditEventTypesResponse {
  event_types: string[]
}

export interface AuditVerifyResponse {
  valid: boolean
  checked: number
  broken_at: number | null
  reason: string | null
}

export type AuditExportFormat = 'csv' | 'xlsx'

export interface ManualSupplierQuoteLineRequest {
  line_number: number
  description: string
  tender_item_id: string
  quantity: string
  unit: UnitOfMeasure
  unit_price_net: string
  moq?: string | null
  pack_size?: number | null
  delivery_days?: number | null
  notes?: string | null
  volume_tiers?: { min_quantity: string; unit_price_net: string }[]
  attributes?: Record<string, string | number>
}

export interface ManualSupplierQuoteRequest {
  tender_id: string
  supplier_name: string
  supplier_contact_email?: string | null
  quote_reference: string
  valid_until?: string | null
  payment_terms?: string | null
  incoterms?: string | null
  delivery_days?: number | null
  lines: ManualSupplierQuoteLineRequest[]
}

export interface SupplierQuoteUpdateLineRequest {
  line_number: number
  description: string
  tender_item_id?: string | null
  quantity: string
  unit: UnitOfMeasure
  unit_price_net: string
  moq?: string | null
  pack_size?: number | null
  delivery_days?: number | null
  notes?: string | null
  volume_tiers?: { min_quantity: string; unit_price_net: string }[]
  attributes?: Record<string, number>
}

export interface SupplierQuoteUpdateRequest {
  supplier_name?: string | null
  supplier_contact_email?: string | null
  quote_reference?: string | null
  valid_until?: string | null
  payment_terms?: string | null
  incoterms?: string | null
  delivery_days?: number | null
  currency?: Currency | null
  notes?: string | null
  lines?: SupplierQuoteUpdateLineRequest[]
}

export interface OfferLineUpdateRequest {
  line_id?: string | null
  position_number?: string | null
  margin_rate?: string | null
  margin_mode?: MarginMode | null
  discount_rate?: string | null
  vat_rate?: string | null
  unit_price_net?: string | null
  quantity?: string | null
}

export interface OfferLineCreateRequest {
  position_number: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  cost_unit_price_net: string
  margin_rate?: string | null
  margin_mode?: MarginMode
  discount_rate?: string | null
  vat_rate?: string | null
  unit_price_net?: string | null
}

export interface OfferUpdateRequest {
  customer_name?: string | null
  customer_contact_email?: string | null
  valid_until?: string | null
  freight_flat_net?: string | null
  pallet_unit_net?: string | null
  pallet_count?: number | null
  lines?: OfferLineUpdateRequest[]
  add_lines?: OfferLineCreateRequest[]
  remove_line_ids?: string[]
  remove_positions?: string[]
}

export interface OfferCreateLineRequest {
  position_number: string
  description: string
  quantity: string
  unit: UnitOfMeasure
  cost_unit_price_net?: string | null
  unit_price_net?: string | null
  margin_rate?: string | null
  margin_mode?: MarginMode | null
  discount_rate?: string | null
  vat_rate?: string | null
}

export interface OfferCreateRequest {
  customer_name: string
  offer_number?: string | null
  customer_contact_email?: string | null
  customer_reference?: string | null
  valid_until?: string | null
  margin_rate?: string
  margin_mode?: MarginMode
  discount_rate?: string
  vat_rate?: string
  freight_flat_net?: string
  pallet_unit_net?: string
  pallet_count?: number
  payment_terms?: string | null
  delivery_terms?: string | null
  notes?: string | null
  lines: OfferCreateLineRequest[]
}

export interface OfferReviseRequest {
  offer_number?: string | null
  valid_until?: string | null
}

export interface OfferRejectRequest {
  reason: string
  return_to_draft?: boolean
}

export interface OfferSendRequest {
  transport?: 'email' | 'external'
  channel?: 'auto' | 'zoho' | 'smtp'
  to_email?: string | null
  cc_emails?: string[]
  subject?: string | null
  message?: string | null
}

export interface OfferStatusRequest {
  status: 'ACCEPTED' | 'REJECTED' | 'EXPIRED'
  note?: string | null
}

export interface RfqSupplier {
  supplier_id?: string | null
  name: string
  email: string
  contact_name?: string | null
}

export type RfqTransport = 'auto' | 'n8n' | 'smtp' | 'zoho_oauth'

export interface RfqDispatchRequest {
  tender_id?: string
  private_purchase_id?: string
  suppliers: RfqSupplier[]
  response_deadline?: string | null
  notes?: string | null
  transport?: RfqTransport
}

export interface RfqDelivery {
  supplier_id?: string | null
  name?: string
  email: string
  status: 'sent' | 'failed' | 'dispatched'
  error?: string
  provider_message_id?: string
  email_message_id?: string
}

export interface RfqDispatchResponse {
  status: string
  dispatch_status?: 'SENT'
  transport?: 'n8n' | 'smtp' | 'zoho_oauth'
  event_id: string
  idempotency_key: string
  webhook_status?: number
  n8n_response?: Record<string, unknown> | string | null
  recipient_count?: number
  recipients?: string[]
  provider_message_ids?: string[]
  email_message_ids?: string[]
  deliveries?: RfqDelivery[]
  replayed: boolean
  audit_recorded?: boolean
}

export interface ActivityEvent {
  id: number
  occurred_at: string
  event_type: string
  actor: string
  entity_type: string
  entity_id: string
  payload: Record<string, unknown>
}

export interface ActivityResponse {
  events: ActivityEvent[]
  count: number
}

export interface OpsSummary {
  tenders: number
  offers: number
  pending_approvals: number
  invoices: number
  overdue_invoices: number
  gross_invoiced: string
  gross_paid: string
  currency: Currency
}

export interface InvoiceDetailResponse {
  invoice: Invoice
  events: InvoiceEvent[]
  event_chain_valid: boolean
}

export interface InvoiceEvent {
  id: string
  invoice_id: string
  sequence: number
  event_type: string
  occurred_at: string
  actor: string | null
  amount: string | null
  reference: string | null
  payload: Record<string, unknown>
  prev_hash: string
  entry_hash: string
}

export interface CreditNoteLine {
  description: string
  net_amount: string
  vat_rate: string
  tax_amount: string
  gross_amount: string
}

export interface CreditNote {
  id: string
  invoice_id: string
  credit_note_number: string
  issue_date: string
  status: string
  reason: string
  total_net: string
  total_vat: string
  total_gross: string
  vat_breakdown: InvoiceVatSplit[]
  lines: CreditNoteLine[]
  artifacts: Record<string, InvoiceArtifact>
}

export interface InvoiceCancelRequest {
  reason: string
}

export interface InvoiceCancelResponse {
  invoice: Invoice
  events: InvoiceEvent[]
}

export interface InvoiceEmailRequest {
  recipient?: string
  channel?: 'auto' | 'zoho' | 'smtp'
  cc_emails?: string[]
  subject?: string
  message?: string
  body?: string
}

export interface InvoiceEmailDelivery {
  recipient: string
  channel?: string | null
  cc_emails?: string[]
  subject?: string
  artifacts: string[]
}

export interface InvoiceEmailResponse {
  invoice: Invoice
  events: InvoiceEvent[]
  delivery: InvoiceEmailDelivery
}

export interface InvoiceCreditRequest {
  amount?: string
  reason: string
  issue_date?: string
}

export interface InvoiceCreditResponse {
  credit_note: CreditNote
  invoice: Invoice | null
  events: InvoiceEvent[]
}

export interface InvoiceCreditNotesResponse {
  invoice_id: string
  credit_notes: CreditNote[]
}

export interface OfferListResponse {
  offers: CustomerOffer[]
  count: number
  limit: number
  offset: number
}

export interface MatchCandidate {
  catalog_article_id: string | null
  supplier_id: string | null
  supplier_name: string | null
  article_number: string
  description: string
  unit: UnitOfMeasure | null
  unit_price_net: string | null
  pack_size: number | null
  moq: string | null
  score: number
  lexical_score: number
  semantic_score: number | null
  matched_attributes: string[]
  reasons: string[]
  tender_item_id?: string | null
  lot_number?: string | null
}

export interface MatchGroup {
  position_number: string
  lot_number: string | null
  tender_item_id: string
  matches: MatchCandidate[]
}

export interface MatchResponse {
  tender_id: string
  matches: Record<string, MatchCandidate[]>
  match_groups?: MatchGroup[]
}

export interface PricingResponse {
  offer: CustomerOffer
  warnings: string[]
  line_previews?: OfferLinePreview[]
}

export interface InvoicePaymentRequest {
  amount: string
  reference?: string
}

export interface InvoicePaymentResponse {
  invoice: Invoice
  events: InvoiceEvent[]
}

export interface QuotationSyncCounts {
  pending: number
  processing: number
  succeeded: number
  failed: number
  skipped: number
}

export interface OutboxStatus {
  quotation_sync: QuotationSyncCounts
  doctypes?: Record<string, number>
  total: number
}

export interface CatalogOverride {
  id: string
  supplier_id: string
  supplier_name: string
  article_number: string
  description: string
  material: string | null
  color: string | null
  glove_size: string
  unit: string | null
  unit_price_net: string | null
  pack_size: number | null
  manual_overrides: string[]
  updated_at: string
}

export interface CatalogOverrideListResponse {
  overrides: CatalogOverride[]
  count: number
  limit: number
  offset: number
}

export interface CatalogArticle {
  id: string
  supplier_id: string | null
  supplier_name: string | null
  article_number: string
  description: string
  material: MaterialType | null
  color: StandardizedColor | null
  glove_size: GloveSize
  unit: UnitOfMeasure | null
  unit_price_net: string | null
  pack_size: number | null
  attributes: Record<string, unknown>
  manual_overrides: string[]
  embedding_model: string | null
  has_embedding: boolean
  last_imported_at: string | null
  updated_at: string
}

export interface CatalogArticleListResponse {
  articles: CatalogArticle[]
  count: number
  limit: number
  offset: number
}

export interface CatalogArticleCreateRequest {
  supplier_name: string
  article_number: string
  description: string
  material?: MaterialType | null
  color?: StandardizedColor | null
  glove_size?: GloveSize
  unit?: UnitOfMeasure | null
  unit_price_net?: string | null
  pack_size?: number | null
  attributes?: Record<string, unknown>
}

export interface CatalogImportResponse {
  imported: {
    articles: number
    filename: string
    embedding_model: string
    suppliers: number
    created: number
    updated: number
    upserted: number
    duplicates: number
  }
}

export type CatalogOverrideMode = 'add' | 'replace' | 'clear'

export interface CatalogOverrideRequest {
  supplier_name: string
  article_number: string
  fields: string[]
  mode: CatalogOverrideMode
}

export type QuotationSyncStatus = 'pending' | 'processing' | 'succeeded' | 'failed' | 'skipped'

export type ErpNextDoctype =
  | 'Quotation'
  | 'Sales Order'
  | 'Purchase Order'
  | 'Sales Invoice'
  | 'Purchase Invoice'
  | 'Payment Entry'

export interface QuotationSyncJob {
  id: string
  offer_id: string | null
  offer_number: string
  doctype: ErpNextDoctype
  reference_type: string
  reference_id: string | null
  payload?: Record<string, unknown>
  document_name: string | null
  status: QuotationSyncStatus
  attempts: number
  max_attempts: number
  available_at: string
  quotation_name: string | null
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface OutboxJobsResponse {
  jobs: QuotationSyncJob[]
  total: number
  limit: number
  offset: number
  doctype_counts?: Record<string, number>
}

export interface OutboxRetryResponse {
  job: QuotationSyncJob
}

export type WorkerRunType = 'scrape' | 'ingestion'
export type WorkerRunStatus = 'running' | 'succeeded' | 'failed' | 'skipped' | 'cancelled'

export interface WorkerRun {
  id: string
  run_type: WorkerRunType
  resource: string
  status: WorkerRunStatus
  worker_id: string
  started_at: string
  finished_at: string | null
  duration_ms: number | null
  items_processed: number
  errors_count: number
  error: string | null
  details: Record<string, unknown>
}

export interface WorkerRunsResponse {
  runs: WorkerRun[]
  count: number
  limit: number
  offset: number
}

export type IngestionJobStatus = 'pending' | 'processing' | 'completed' | 'failed' | 'skipped'

export interface IngestionJob {
  id: string
  tender_id: string
  tender_number: string | null
  tender_title: string | null
  portal_name: string
  status: IngestionJobStatus
  attempts: number
  max_attempts: number
  quarantined: boolean
  quarantine_reason: string | null
  last_error: string | null
  attachment_count: number
  available_at: string | null
  locked_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface IngestionJobsResponse {
  jobs: IngestionJob[]
  count: number
  limit: number
  offset: number
  status_counts: Record<IngestionJobStatus, number>
  quarantine_count: number
}

export interface PortalTargetSummary {
  id: string
  name: string
  engine: string
  enabled: boolean
  api_feed: boolean
}

export interface PortalsResponse {
  portals: PortalTargetSummary[]
  count: number
}

export type SourceStatus =
  | 'active'
  | 'known_disabled'
  | 'family_compatible'
  | 'needs_audit'
  | 'requires_auth'
  | 'blocked'
  | 'unreachable'
  | 'unsupported'

export interface SourceRegistryEntry {
  index: number
  id: string
  label: string
  url: string
  domain: string
  country: string
  region: string | null
  group: string
  adapter: string
  family: string
  status: SourceStatus
  enabled: boolean
  target_id?: string
  resolved_url?: string
  note?: string
}

export interface SourceRegistrySummary {
  total: number
  enabled: number
  unique_domains: number
  by_status: Partial<Record<SourceStatus, number>>
  by_adapter: Record<string, number>
  by_group: Record<string, number>
  by_country: Record<string, number>
}

export interface SourceRegistryResponse {
  summary: SourceRegistrySummary
  sources: SourceRegistryEntry[]
  count: number
  total: number
}

export interface ProbeIssue {
  url: string
  code: string
  message: string
}

export interface ProbeReport {
  read_only: boolean
  probed_at: string
  elapsed_seconds: number
  portal: {
    id: string
    name: string
    engine: string
    start_url: string
    enabled: boolean
    api_feed: boolean
  }
  max_pages: number
  pages_fetched: number
  notices_discovered: number
  notices_parsed: number
  skipped: {
    cpv: number
    invalid: number
    stale: number
  }
  details_fetched: number
  detail_pages_parsed: number
  positions_parsed: number
  notices_with_positions: number
  zero_positions: boolean
  errors: string[]
  issues: ProbeIssue[]
  issues_truncated: number
  warnings: string[]
  zero_results: boolean
}

export interface WorkerCommand {
  id: string
  command_type: 'scrape' | 'ingestion'
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  portal: string | null
  max_pages: number | null
  batch_limit: number | null
  pid: number | null
  requested_by: string
  started_at: string | null
  finished_at: string | null
  error: string | null
  details: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface WorkerCommandsResponse {
  commands: WorkerCommand[]
  count: number
  limit: number
  offset: number
}

export interface WorkerCommandResponse {
  accepted: boolean
  action: 'scrape' | 'ingestion'
  command: string[]
  pid: number
  worker_command: WorkerCommand
}

export interface ReleaseStaleLocksResponse {
  released: number
  older_than_seconds: number
}

export interface SupplierContact {
  id: string
  name: string
  role: string | null
  email: string | null
  phone: string | null
  is_primary: boolean
}

export interface Supplier {
  id: string
  name: string
  legal_name: string | null
  erpnext_supplier_id: string | null
  email: string | null
  phone: string | null
  website: string | null
  product_categories: string[]
  street: string | null
  postal_code: string | null
  city: string | null
  country_code: string
  payment_terms: string | null
  delivery_days: number | null
  notes: string | null
  relationship_type: 'subcontracting_partner' | 'supplier' | 'competitor' | null
  is_active: boolean
  contacts: SupplierContact[]
  primary_contact_name: string | null
  primary_contact_email: string | null
  contact_count: number
  created_at: string
  updated_at: string
}

export interface SuppliersResponse {
  suppliers: Supplier[]
  count: number
  limit: number
  offset: number
}

export interface Customer {
  id: string
  name: string
  legal_name: string | null
  street: string
  postal_code: string
  city: string
  country_code: string
  vat_id: string | null
  leitweg_id: string | null
  payment_terms: string | null
  contact_name: string | null
  contact_email: string | null
  phone: string | null
  notes: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface CustomersResponse {
  customers: Customer[]
  count: number
  limit: number
  offset: number
}

export interface OfferVatSplit {
  rate: string
  taxable_amount: string
  tax_amount: string
}

export interface OfferDetailResponse {
  offer: CustomerOffer
  vat_breakdown: OfferVatSplit[]
}

export interface ApproveOfferResponse {
  offer: CustomerOffer
  artifacts: Record<string, InvoiceArtifact> | null
  erpnext: {
    status: string
    job_id?: string
    quotation_name?: string
    created?: boolean
    reason?: string
  }
  created: boolean
}

export interface InvoiceBuyerPayload {
  street: string
  city: string
  postal_code: string
  country_code?: string
  vat_id?: string | null
  email?: string | null
}

export interface InvoiceRequestPayload {
  buyer: InvoiceBuyerPayload
  buyer_reference: string
  due_date: string
  delivery_date?: string | null
  issue_date?: string | null
  iban?: string | null
  payment_terms?: string | null
}

export interface InvoiceArtifact {
  object_name: string
  download_url: string
  media_type: string
}

export interface ApproveOfferPayload {
  offer: CustomerOffer
  invoice?: InvoiceRequestPayload
}