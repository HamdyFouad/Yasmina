"""Canonical domain enumerations for Project Yasmina.

All enums subclass :class:`enum.StrEnum`, so members are plain ``str`` values at
runtime (JSON/DB friendly) while Pydantic v2 ``strict=True`` models only accept
actual enum members — never the raw German text extracted by parsers or LLMs.
Raw text must be mapped here via :mod:`src.parsers.normalizers`.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "AnalysisMode",
    "AuditEventType",
    "ClamAVStatus",
    "CompanyStage",
    "Currency",
    "CustomerOfferStatus",
    "DocumentAccessStatus",
    "DocumentExtractionStatus",
    "DocumentGroup",
    "DocumentSource",
    "EmailAccountStatus",
    "EmailDirection",
    "EmailProvider",
    "GloveSize",
    "InvoiceStatus",
    "MarginMode",
    "MaterialType",
    "ProcurementProcedure",
    "PrivateCompanyType",
    "PrivateOpportunityStatus",
    "PrivateRecordType",
    "PurchaseOrderStatus",
    "QualificationVerdict",
    "Role",
    "StandardizedColor",
    "SupplierInvoiceStatus",
    "SupplierQuoteStatus",
    "TenderSourceFormat",
    "TenderStatus",
    "UnitOfMeasure",
]


class GloveSize(StrEnum):
    """EN 420 / EN 388 protective-glove sizes.

    The numeric EN 420 scale (5 … 11) is mapped onto these buckets by
    :func:`src.parsers.normalizers.normalize_glove_size`.
    """

    XS = "XS"
    S = "S"
    M = "M"
    L = "L"
    XL = "XL"
    XXL = "XXL"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Role(StrEnum):
    """API authorization roles."""

    ADMIN = "admin"
    SALES = "sales"
    APPROVER = "approver"
    VIEWER = "viewer"


class StandardizedColor(StrEnum):
    """Normalized colour vocabulary for gloves, bags and paper products."""

    BLUE = "BLUE"
    BLACK = "BLACK"
    YELLOW = "YELLOW"
    RED = "RED"
    GREEN = "GREEN"
    GREY = "GREY"
    BROWN = "BROWN"
    ORANGE = "ORANGE"
    PINK = "PINK"
    PURPLE = "PURPLE"
    WHITE = "WHITE"
    TRANSPARENT = "TRANSPARENT"
    CLEAR = "CLEAR"
    NATURAL = "NATURAL"
    PRINTED_MULTICOLOR = "PRINTED_MULTICOLOR"
    UNKNOWN = "UNKNOWN"


class MaterialType(StrEnum):
    """Normalized material vocabulary for gloves, bags and paper towels."""

    NITRILE = "NITRILE"
    LATEX = "LATEX"
    VINYL = "VINYL"
    NEOPRENE = "NEOPRENE"
    BUTYL = "BUTYL"
    PVC = "PVC"
    POLYETHYLENE = "POLYETHYLENE"
    POLYPROPYLENE = "POLYPROPYLENE"
    PAPER = "PAPER"
    RECYCLED_PAPER = "RECYCLED_PAPER"
    COTTON = "COTTON"
    MICROFIBER = "MICROFIBER"
    MIXED = "MIXED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class UnitOfMeasure(StrEnum):
    """Normalized packaging / measurement units used by the pricing engine."""

    STUECK = "STUECK"
    PACK = "PACK"
    KARTON = "KARTON"
    PALETTE = "PALETTE"
    ROLLE = "ROLLE"
    KILOGRAMM = "KILOGRAMM"
    LITER = "LITER"
    METER = "METER"
    QUADRATMETER = "QUADRATMETER"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Currency(StrEnum):
    """ISO-4217 currencies supported by the trading engine."""

    EUR = "EUR"
    USD = "USD"
    CHF = "CHF"


class TenderSourceFormat(StrEnum):
    """Origin format of an ingested tender."""

    GAEB_X83 = "GAEB_X83"
    GAEB_D83 = "GAEB_D83"
    GAEB_X84 = "GAEB_X84"
    PDF_DOCLING = "PDF_DOCLING"
    PORTAL = "PORTAL"
    API = "API"
    MANUAL = "MANUAL"


class TenderStatus(StrEnum):
    """Lifecycle of a tender (Ausschreibung)."""

    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    CLOSED = "CLOSED"
    IN_EVALUATION = "IN_EVALUATION"
    AWARDED = "AWARDED"
    CANCELLED = "CANCELLED"
    ARCHIVED = "ARCHIVED"


class ProcurementProcedure(StrEnum):
    """German procurement procedure types (Vergabeart)."""

    OPEN_PROCEDURE = "OPEN_PROCEDURE"
    RESTRICTED_PROCEDURE = "RESTRICTED_PROCEDURE"
    NEGOTIATED_PROCEDURE = "NEGOTIATED_PROCEDURE"
    COMPETITIVE_DIALOGUE = "COMPETITIVE_DIALOGUE"
    DIRECT_AWARD = "DIRECT_AWARD"


class SupplierQuoteStatus(StrEnum):
    """Lifecycle of an inbound supplier quotation."""

    RECEIVED = "RECEIVED"
    NORMALIZED = "NORMALIZED"
    VALIDATED = "VALIDATED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class PurchaseOrderStatus(StrEnum):
    """Procurement lifecycle of a purchase order."""

    DRAFT = "DRAFT"
    SENT = "SENT"
    CONFIRMED = "CONFIRMED"
    PARTIALLY_DELIVERED = "PARTIALLY_DELIVERED"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class SupplierInvoiceStatus(StrEnum):
    """Matching and review state of an incoming supplier invoice."""

    PENDING = "PENDING"
    MATCHED = "MATCHED"
    EXCEPTION = "EXCEPTION"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class MarginMode(StrEnum):
    """How a customer-offer line derives its selling price from cost."""

    MARKUP = "markup"
    GROSS = "gross"


class CustomerOfferStatus(StrEnum):
    """Lifecycle of an outbound customer offer (Angebot)."""

    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SENT = "SENT"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"


class CompanyStage(StrEnum):
    STARTUP = "startup"
    GROWING = "growing"
    ESTABLISHED = "established"


class DocumentAccessStatus(StrEnum):
    NOT_CHECKED = "not_checked"
    DOWNLOADED = "downloaded"
    PORTAL_LOGIN_REQUIRED = "portal_login_required"
    NO_ATTACHMENTS = "no_attachments"
    MANUAL_UPLOADED = "manual_uploaded"
    ERROR = "error"


class DocumentSource(StrEnum):
    PORTAL_AUTO = "portal_auto"
    MANUAL_UPLOAD = "manual_upload"
    ZIP_EXTRACTED = "zip_extracted"


class ClamAVStatus(StrEnum):
    CLEAN = "clean"
    QUARANTINED = "quarantined"
    SKIPPED_DEV = "skipped_dev"


class DocumentExtractionStatus(StrEnum):
    PENDING = "pending"
    EXTRACTED = "extracted"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"


class DocumentGroup(StrEnum):
    ANNOUNCEMENT = "announcement"
    FURTHER_DOCUMENTS = "further_documents"


class EmailProvider(StrEnum):
    ZOHO_MAIL = "zoho_mail"


class EmailAccountStatus(StrEnum):
    ACTIVE = "active"
    REAUTH_REQUIRED = "reauth_required"
    DISCONNECTED = "disconnected"


class EmailDirection(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class EmailQuoteParseStatus(StrEnum):
    EXTRACTED = "extracted"
    NO_QUOTE_FOUND = "no_quote_found"


class AwardSourcePortal(StrEnum):
    TED = "ted"
    OEFFENTLICHE_VERGABE = "oeffentliche_vergabe"
    BUND = "bund"
    MANUAL = "manual"


class PrivateRecordType(StrEnum):
    PRIVATE_RFP = "private_rfp"
    PRIVATE_SUPPLIER = "private_supplier"
    CORPORATE_BUYER_PORTAL = "corporate_buyer_portal"


class PrivateCompanyType(StrEnum):
    PRIVATE_ENTERPRISE = "private_enterprise"
    MANUFACTURER = "manufacturer"
    WHOLESALER = "wholesaler"
    HOSPITALITY_HEALTHCARE = "hospitality_healthcare"
    FACILITY_SERVICE = "facility_service"
    B2B_MARKETPLACE = "b2b_marketplace"
    OTHER = "other"


class PrivateOpportunityStatus(StrEnum):
    NEW = "new"
    REVIEWED = "reviewed"
    CONTACTED = "contacted"
    PROMOTED = "promoted"
    ARCHIVED = "archived"


class PrivateFitVerdict(StrEnum):
    """Deterministic Go/No-Go recommendation for a private-sector lead."""

    PURSUE = "pursue"
    REVIEW = "review"
    SKIP = "skip"


class SupplierRelationshipType(StrEnum):
    SUBCONTRACTING_PARTNER = "subcontracting_partner"
    SUPPLIER = "supplier"
    COMPETITOR = "competitor"


class WinnerSizeTier(StrEnum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


class OutreachDraftStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    SENT = "sent"


class QualificationVerdict(StrEnum):
    RECOMMENDED = "RECOMMENDED"
    CONSIDER = "CONSIDER"
    SKIP = "SKIP"
    NEEDS_DOCUMENTS = "NEEDS_DOCUMENTS"


class AnalysisMode(StrEnum):
    DEEPSEEK_LLM = "deepseek_llm"
    HEURISTIC_FALLBACK = "heuristic_fallback"


class AuditEventType(StrEnum):
    """Event vocabulary for the append-only, hash-chained audit log."""

    TENDER_INGESTED = "TENDER_INGESTED"
    TENDER_OWNER_ASSIGNED = "TENDER_OWNER_ASSIGNED"
    TENDER_ITEM_NORMALIZED = "TENDER_ITEM_NORMALIZED"
    SUPPLIER_QUOTE_INGESTED = "SUPPLIER_QUOTE_INGESTED"
    SUPPLIER_QUOTE_ACCEPTED = "SUPPLIER_QUOTE_ACCEPTED"
    SUPPLIER_QUOTE_UPDATED = "SUPPLIER_QUOTE_UPDATED"
    SUPPLIER_QUOTE_REJECTED = "SUPPLIER_QUOTE_REJECTED"
    SUPPLIER_QUOTE_DELETED = "SUPPLIER_QUOTE_DELETED"
    PURCHASE_ORDER_CREATED = "PURCHASE_ORDER_CREATED"
    PURCHASE_ORDER_STATUS_CHANGED = "PURCHASE_ORDER_STATUS_CHANGED"
    PO_PDF_GENERATED = "PO_PDF_GENERATED"
    PO_SENT = "PO_SENT"
    DELIVERY_NOTE_PDF_GENERATED = "DELIVERY_NOTE_PDF_GENERATED"
    GOODS_RECEIPT_RECORDED = "GOODS_RECEIPT_RECORDED"
    SUPPLIER_INVOICE_RECORDED = "SUPPLIER_INVOICE_RECORDED"
    SUPPLIER_INVOICE_MATCHED = "SUPPLIER_INVOICE_MATCHED"
    SUPPLIER_INVOICE_APPROVED = "SUPPLIER_INVOICE_APPROVED"
    SUPPLIER_INVOICE_REJECTED = "SUPPLIER_INVOICE_REJECTED"
    SYSTEM_AUDIT_EXPORTED = "SYSTEM_AUDIT_EXPORTED"
    SYSTEM_EXPORT_GENERATED = "SYSTEM_EXPORT_GENERATED"
    OFFER_PRICED = "OFFER_PRICED"
    OFFER_APPROVED = "OFFER_APPROVED"
    OFFER_UPDATED = "OFFER_UPDATED"
    OFFER_DELETED = "OFFER_DELETED"
    OFFER_SENT = "OFFER_SENT"
    OFFER_STATUS_CHANGED = "OFFER_STATUS_CHANGED"
    OFFER_SUBMITTED_FOR_APPROVAL = "OFFER_SUBMITTED_FOR_APPROVAL"
    OFFER_PDF_GENERATED = "OFFER_PDF_GENERATED"
    OFFER_XLSX_GENERATED = "OFFER_XLSX_GENERATED"
    OFFER_CREATED = "OFFER_CREATED"
    OFFER_REVISED = "OFFER_REVISED"
    OFFER_REJECTED = "OFFER_REJECTED"
    INVOICE_ISSUED = "INVOICE_ISSUED"
    INVOICE_PAYMENT_RECORDED = "INVOICE_PAYMENT_RECORDED"
    INVOICE_CREDITED = "INVOICE_CREDITED"
    INVOICE_CANCELLED = "INVOICE_CANCELLED"
    INVOICE_EMAILED = "INVOICE_EMAILED"
    INVOICE_DUNNING_RUN = "INVOICE_DUNNING_RUN"
    ERP_QUOTATION_CREATED = "ERP_QUOTATION_CREATED"
    ERP_SALES_ORDER_CREATED = "ERP_SALES_ORDER_CREATED"
    ERP_PURCHASE_ORDER_CREATED = "ERP_PURCHASE_ORDER_CREATED"
    ERP_SALES_INVOICE_CREATED = "ERP_SALES_INVOICE_CREATED"
    ERP_CREDIT_NOTE_CREATED = "ERP_CREDIT_NOTE_CREATED"
    ERP_PURCHASE_INVOICE_CREATED = "ERP_PURCHASE_INVOICE_CREATED"
    ERP_PAYMENT_ENTRY_CREATED = "ERP_PAYMENT_ENTRY_CREATED"
    RFQ_DISPATCHED = "RFQ_DISPATCHED"
    GAEB_EXPORTED = "GAEB_EXPORTED"
    CLAMAV_SCAN_CLEAN = "CLAMAV_SCAN_CLEAN"
    CLAMAV_SCAN_REJECTED = "CLAMAV_SCAN_REJECTED"
    SYSTEM_SECURITY_ALERT = "SYSTEM_SECURITY_ALERT"
    USER_LOGIN_SUCCEEDED = "USER_LOGIN_SUCCEEDED"
    USER_LOGIN_FAILED = "USER_LOGIN_FAILED"
    USER_LOGOUT = "USER_LOGOUT"
    USER_LOGGED_OUT_ALL_DEVICES = "USER_LOGGED_OUT_ALL_DEVICES"
    USER_CREATED = "USER_CREATED"
    USER_PASSWORD_CHANGED = "USER_PASSWORD_CHANGED"
    USER_PASSWORD_RESET_REQUESTED = "USER_PASSWORD_RESET_REQUESTED"
    USER_PASSWORD_RESET_COMPLETED = "USER_PASSWORD_RESET_COMPLETED"
    USER_MFA_ENABLED = "USER_MFA_ENABLED"
    USER_MFA_DISABLED = "USER_MFA_DISABLED"
    USER_MFA_RECOVERY_CODE_USED = "USER_MFA_RECOVERY_CODE_USED"
    USER_ROLES_CHANGED = "USER_ROLES_CHANGED"
    USER_EMAIL_CHANGED = "USER_EMAIL_CHANGED"
    USER_LOCKED = "USER_LOCKED"
    USER_UNLOCKED = "USER_UNLOCKED"
    SYSTEM_TOKEN_CLEANUP = "SYSTEM_TOKEN_CLEANUP"
    SYSTEM_BACKUP_COMPLETED = "SYSTEM_BACKUP_COMPLETED"
    SYSTEM_CATALOG_ARTICLE_CREATED = "SYSTEM_CATALOG_ARTICLE_CREATED"
    SYSTEM_CATALOG_IMPORTED = "SYSTEM_CATALOG_IMPORTED"
    SYSTEM_CATALOG_REINDEXED = "SYSTEM_CATALOG_REINDEXED"
    SYSTEM_OUTBOX_RETRIED = "SYSTEM_OUTBOX_RETRIED"
    SYSTEM_INGESTION_RETRIED = "SYSTEM_INGESTION_RETRIED"
    SYSTEM_INGESTION_DISCARDED = "SYSTEM_INGESTION_DISCARDED"
    SYSTEM_INGESTION_TRIGGERED = "SYSTEM_INGESTION_TRIGGERED"
    SYSTEM_INGESTION_LOCKS_RELEASED = "SYSTEM_INGESTION_LOCKS_RELEASED"
    SYSTEM_PORTAL_PROBED = "SYSTEM_PORTAL_PROBED"
    SYSTEM_WORKER_SCRAPE_TRIGGERED = "SYSTEM_WORKER_SCRAPE_TRIGGERED"
    SYSTEM_WORKER_RUNS_PURGED = "SYSTEM_WORKER_RUNS_PURGED"
    SYSTEM_WORKER_COMMAND_CANCELLED = "SYSTEM_WORKER_COMMAND_CANCELLED"
    SYSTEM_SUPPLIER_CREATED = "SYSTEM_SUPPLIER_CREATED"
    SYSTEM_SUPPLIER_UPDATED = "SYSTEM_SUPPLIER_UPDATED"
    SYSTEM_SUPPLIER_DEACTIVATED = "SYSTEM_SUPPLIER_DEACTIVATED"
    SYSTEM_CUSTOMER_CREATED = "SYSTEM_CUSTOMER_CREATED"
    SYSTEM_CUSTOMER_UPDATED = "SYSTEM_CUSTOMER_UPDATED"
    SYSTEM_CUSTOMER_DEACTIVATED = "SYSTEM_CUSTOMER_DEACTIVATED"
    SYSTEM_INTEGRATION_RESERVATIONS_RECLAIMED = "SYSTEM_DISPATCH_RECLAIMED"
    SYSTEM_MIGRATION = "SYSTEM_MIGRATION"
    SYSTEM_COMPANY_PROFILE_UPDATED = "SYSTEM_COMPANY_PROFILE_UPDATED"
    SYSTEM_BRANDING_LOGO_UPDATED = "SYSTEM_BRANDING_LOGO_UPDATED"
    SYSTEM_BRANDING_LOGO_RESET = "SYSTEM_BRANDING_LOGO_RESET"
    TENDER_QUALIFICATION_EVALUATED = "TENDER_QUALIFICATION_EVALUATED"
    TENDER_DOCUMENT_DOWNLOADED = "TENDER_DOCUMENT_DOWNLOADED"
    TENDER_DOCUMENT_VIEWED = "TENDER_DOCUMENT_VIEWED"
    TENDER_DOCUMENTS_ZIPPED = "TENDER_DOCUMENTS_ZIPPED"
    TENDER_DOCUMENTS_FETCHED = "TENDER_DOCUMENTS_FETCHED"
    EMAIL_ACCOUNT_CONNECTED = "EMAIL_ACCOUNT_CONNECTED"
    EMAIL_ACCOUNT_DISCONNECTED = "EMAIL_ACCOUNT_DISCONNECTED"
    EMAIL_ACCOUNT_REAUTH_REQUIRED = "EMAIL_ACCOUNT_REAUTH_REQUIRED"
    EMAIL_ATTACHMENT_VIEWED = "EMAIL_ATTACHMENT_VIEWED"
    EMAIL_LINKED_TO_TENDER = "EMAIL_LINKED_TO_TENDER"
    EMAIL_SYNCED = "EMAIL_SYNCED"
    EMAIL_SENT = "EMAIL_SENT"
    OFFER_DRAFT_CREATED_FROM_EMAIL = "OFFER_DRAFT_CREATED_FROM_EMAIL"
    AWARD_NOTICES_SYNCED = "AWARD_NOTICES_SYNCED"
    WINNER_PROMOTED_TO_SUPPLIER = "WINNER_PROMOTED_TO_SUPPLIER"
    OUTREACH_DRAFT_CREATED = "OUTREACH_DRAFT_CREATED"
    OUTREACH_DRAFT_SENT = "OUTREACH_DRAFT_SENT"
    PRIVATE_DISCOVERY_RUN = "PRIVATE_DISCOVERY_RUN"
    PRIVATE_OPPORTUNITIES_IMPORTED = "PRIVATE_OPPORTUNITIES_IMPORTED"
    PRIVATE_OPPORTUNITY_CONVERTED = "PRIVATE_OPPORTUNITY_CONVERTED"
    PRIVATE_OPPORTUNITY_PROMOTED = "PRIVATE_OPPORTUNITY_PROMOTED"
    PRIVATE_OUTREACH_DRAFT_CREATED = "PRIVATE_OUTREACH_DRAFT_CREATED"
    PRIVATE_QUALIFICATION_EVALUATED = "PRIVATE_QUALIFICATION_EVALUATED"
    PRIVATE_SOURCE_CREATED = "PRIVATE_SOURCE_CREATED"
    PRIVATE_SOURCE_DELETED = "PRIVATE_SOURCE_DELETED"
    PRIVATE_SOURCE_UPDATED = "PRIVATE_SOURCE_UPDATED"
    PRIVATE_SOURCES_FETCHED = "PRIVATE_SOURCES_FETCHED"
    PRIVATE_STATUS_CHANGED = "PRIVATE_STATUS_CHANGED"


class InvoiceStatus(StrEnum):
    """Payment and credit lifecycle of an issued invoice."""

    DRAFT = "DRAFT"
    ISSUED = "ISSUED"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    PAID = "PAID"
    OVERDUE = "OVERDUE"
    PARTIALLY_CREDITED = "PARTIALLY_CREDITED"
    CREDITED = "CREDITED"
    CANCELLED = "CANCELLED"
