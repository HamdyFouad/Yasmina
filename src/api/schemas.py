"""Request/response DTOs for the FastAPI business endpoints."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from src.agents.state import LinePricingOverride, OfferRequest
from src.api.security import Role
from src.models.enums import (
    CompanyStage,
    Currency,
    GloveSize,
    MarginMode,
    MaterialType,
    PurchaseOrderStatus,
    StandardizedColor,
    UnitOfMeasure,
)
from src.models.schemas import CustomerOffer, SupplierQuote
from src.services.quote_packaging import normalize_packaging_attributes
from src.services.supplier_categories import normalize_categories

__all__ = [
    "ApprovalPayload",
    "CatalogArticleCreatePayload",
    "CatalogOverridePayload",
    "CompanyProfilePayload",
    "ConvertPrivateToTenderPayload",
    "CustomerPayload",
    "EmailLinkPayload",
    "EmailSendPayload",
    "InvoiceBuyerPayload",
    "InvoiceCancelPayload",
    "InvoiceCreditPayload",
    "InvoiceEmailPayload",
    "InvoicePaymentPayload",
    "InvoiceRequestPayload",
    "IngestionDiscardPayload",
    "LogoutRequest",
    "ManualSupplierQuoteLinePayload",
    "ManualSupplierQuotePayload",
    "ManualTenderCreatePayload",
    "ManualTenderPositionPayload",
    "MatchPayload",
    "MfaCodePayload",
    "MfaDisablePayload",
    "OfferLineCreatePayload",
    "OfferRequestPayload",
    "PasswordChangePayload",
    "PasswordResetPayload",
    "PasswordResetRequestPayload",
    "PricePayload",
    "PrivateDiscoveryPayload",
    "PrivateOutreachGeneratePayload",
    "PrivateOutreachSavePayload",
    "PrivateSourceFetchPayload",
    "PrivateSourcePayload",
    "PrivateSourceStatusPayload",
    "PrivateStatusPayload",
    "PurchaseOrderCreatePayload",
    "PurchaseOrderStatusPayload",
    "QualifyBatchPayload",
    "QualifyTenderPayload",
    "RFQDispatchPayload",
    "RFQSupplier",
    "RefreshTokenRequest",
    "ReleaseStaleLocksPayload",
    "SupplierInvoiceLinePayload",
    "SupplierInvoicePayload",
    "SupplierQuoteCallbackPayload",
    "SupplierContactPayload",
    "SupplierPayload",
    "TenderOwnerPayload",
    "TokenRequest",
    "UserCreatePayload",
    "WorkerCommandCancelPayload",
    "WorkerIngestionTriggerPayload",
    "WorkerScrapeTriggerPayload",
    "UserRolesPayload",
    "VerifyPayload",
    "WorkflowPayload",
    "parse_customer_offer",
    "parse_supplier_quotes",
]


class TokenRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, min_length=6, max_length=16)
    recovery_code: str | None = Field(default=None, min_length=8, max_length=40)


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=512)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=512)


class PasswordChangePayload(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class PasswordResetRequestPayload(BaseModel):
    username: str = Field(min_length=1, max_length=128)


class PasswordResetPayload(BaseModel):
    token: str = Field(min_length=20, max_length=512)
    new_password: str = Field(min_length=1, max_length=256)


class MfaCodePayload(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class MfaDisablePayload(MfaCodePayload):
    password: str = Field(min_length=1, max_length=256)


class UserCreatePayload(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    email: EmailStr | None = None
    roles: list[Role] = Field(min_length=1)


class UserRolesPayload(BaseModel):
    roles: list[Role] = Field(min_length=1, max_length=4)


class UserEmailPayload(BaseModel):
    """Admin update of a user's notification/reset e-mail address."""

    email: EmailStr


class CatalogArticleCreatePayload(BaseModel):
    """Create one supplier catalogue article from the dashboard."""

    supplier_name: str = Field(min_length=1, max_length=256)
    article_number: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=512)
    material: MaterialType | None = None
    color: StandardizedColor | None = None
    glove_size: GloveSize = GloveSize.NOT_APPLICABLE
    unit: UnitOfMeasure | None = None
    unit_price_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    pack_size: int | None = Field(default=None, gt=0, le=1_000_000)
    moq: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    attributes: dict[str, Any] = Field(default_factory=dict)


class CatalogOverridePayload(BaseModel):
    """Pin, replace or clear manual merge overrides for one catalogue article."""

    supplier_name: str = Field(min_length=1, max_length=256)
    article_number: str = Field(min_length=1, max_length=128)
    fields: list[str] = Field(default_factory=list, max_length=32)
    mode: Literal["add", "replace", "clear"] = "add"

    @model_validator(mode="after")
    def _validate_fields(self) -> CatalogOverridePayload:
        cleaned = [field.strip() for field in self.fields if field.strip()]
        if self.mode != "clear" and not cleaned:
            raise ValueError("fields must contain at least one catalogue field")
        self.fields = list(dict.fromkeys(cleaned))
        return self


class OfferLinePricingPayload(BaseModel):
    """Per-position margin/mode/discount/VAT/quantity override for pricing."""

    tender_item_id: UUID | None = None
    position_number: str | None = Field(default=None, max_length=64)
    margin_rate: Decimal | None = Field(default=None, ge=0, le=5, max_digits=6, decimal_places=4)
    margin_mode: MarginMode | None = None
    discount_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)
    vat_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=4)

    @model_validator(mode="after")
    def _validate_selector_and_values(self) -> OfferLinePricingPayload:
        if self.tender_item_id is None and not (self.position_number or "").strip():
            raise ValueError("each line override needs tender_item_id or position_number")
        if (
            self.margin_rate is None
            and self.margin_mode is None
            and self.discount_rate is None
            and self.vat_rate is None
            and self.quantity is None
        ):
            raise ValueError(
                "each line override needs margin_rate, vat_rate or quantity "
                "(and optionally margin_mode or discount_rate)"
            )
        if (
            self.margin_mode is MarginMode.GROSS
            and self.margin_rate is not None
            and self.margin_rate >= Decimal("1")
        ):
            raise ValueError("gross margin_rate must be less than 1")
        return self


class OfferRequestPayload(BaseModel):
    customer_name: str = Field(min_length=1, max_length=256)
    offer_number: str = Field(min_length=1, max_length=128)
    valid_until: date
    margin_rate: Decimal = Field(default=Decimal("0.15"), ge=0, le=5, max_digits=6, decimal_places=4)
    margin_mode: MarginMode = MarginMode.MARKUP
    discount_rate: Decimal = Field(default=Decimal("0.0000"), ge=0, le=1, max_digits=6, decimal_places=4)
    vat_rate: Decimal = Field(default=Decimal("0.19"), ge=0, le=1, max_digits=6, decimal_places=4)
    customer_contact_email: EmailStr | None = None
    freight_flat_net: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=18, decimal_places=2)
    pallet_unit_net: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=18, decimal_places=2)
    pallet_count: int = Field(default=0, ge=0, le=10_000)
    round_to_moq: bool = False
    line_overrides: list[OfferLinePricingPayload] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _validate_line_override_keys(self) -> OfferRequestPayload:
        keys = [
            str(override.tender_item_id) if override.tender_item_id else override.position_number
            for override in self.line_overrides
        ]
        if len(keys) != len(set(keys)):
            raise ValueError("line overrides must target unique positions")
        if self.margin_mode is MarginMode.GROSS and self.margin_rate >= Decimal("1"):
            raise ValueError("gross margin_rate must be less than 1")
        return self

    def to_request(self) -> OfferRequest:
        return OfferRequest(
            customer_name=self.customer_name,
            offer_number=self.offer_number,
            valid_until=self.valid_until,
            margin_rate=self.margin_rate,
            margin_mode=self.margin_mode,
            discount_rate=self.discount_rate,
            vat_rate=self.vat_rate,
            customer_contact_email=str(self.customer_contact_email) if self.customer_contact_email else None,
            freight_flat_net=self.freight_flat_net,
            pallet_unit_net=self.pallet_unit_net,
            pallet_count=self.pallet_count,
            round_to_moq=self.round_to_moq,
            line_overrides=tuple(
                LinePricingOverride(
                    tender_item_id=override.tender_item_id,
                    position_number=(override.position_number or "").strip() or None,
                    margin_rate=override.margin_rate,
                    vat_rate=override.vat_rate,
                    quantity=override.quantity,
                    margin_mode=override.margin_mode,
                    discount_rate=override.discount_rate,
                )
                for override in self.line_overrides
            ),
        )


class TenderOwnerPayload(BaseModel):
    """Admin-only reassignment of a tender to another active user."""

    owner: str = Field(min_length=1, max_length=128)


class CompanyProfilePayload(BaseModel):
    """Versioned single-tenant capability profile used for bid qualification."""

    company_stage: CompanyStage
    years_in_operation: int = Field(ge=0, le=200)
    annual_revenue_eur: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    max_contract_value_eur: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    has_public_sector_references: bool = False
    reference_count: int = Field(default=0, ge=0, le=10_000)
    max_single_reference_eur: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    certifications: list[str] = Field(default_factory=list, max_length=50)
    target_regions: list[str] = Field(default_factory=list, max_length=50)
    core_product_categories: list[str] = Field(default_factory=list, max_length=100)
    can_use_subcontractors_or_consortium: bool = True
    capability_notes: str | None = Field(default=None, max_length=4000)

    @field_validator("certifications")
    @classmethod
    def _clean_certifications(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 64 for value in cleaned):
            raise ValueError("certifications must be at most 64 characters each")
        return list(dict.fromkeys(cleaned))

    @field_validator("target_regions")
    @classmethod
    def _clean_regions(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip().upper() for value in values if value.strip()]
        if any(not value.isalpha() or len(value) > 8 for value in cleaned):
            raise ValueError("target_regions must be ISO-2 country or short region codes")
        return list(dict.fromkeys(cleaned))

    @field_validator("core_product_categories")
    @classmethod
    def _clean_categories(cls, values: list[str]) -> list[str]:
        return list(normalize_categories(values))

    @model_validator(mode="after")
    def _validate_references(self) -> CompanyProfilePayload:
        if not self.has_public_sector_references and self.reference_count > 0:
            self.has_public_sector_references = True
        return self


class QualifyTenderPayload(BaseModel):
    force: bool = False
    use_llm: bool | None = None


class QualifyBatchPayload(BaseModel):
    tender_ids: list[UUID] | None = Field(default=None, max_length=500)
    force: bool = False
    use_llm: bool | None = None


class IngestionDiscardPayload(BaseModel):
    """Admin reason recorded when a failed ingestion job is discarded."""

    reason: str = Field(default="discarded by operator", min_length=3, max_length=512)


class ReleaseStaleLocksPayload(BaseModel):
    """Age threshold for resetting ingestion jobs stuck in ``processing``."""

    older_than_seconds: int = Field(default=900, ge=60, le=86_400)


class WorkerCommandCancelPayload(BaseModel):
    """Operator reason recorded when a running worker command is cancelled."""

    reason: str = Field(default="cancelled by operator", min_length=3, max_length=512)


class SupplierContactPayload(BaseModel):
    id: UUID | None = None
    name: str = Field(min_length=1, max_length=256)
    role: str | None = Field(default=None, max_length=128)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=64)
    is_primary: bool = False


class SupplierPayload(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    legal_name: str | None = Field(default=None, max_length=256)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=64)
    website: str | None = Field(default=None, max_length=500)
    product_categories: list[str] = Field(default_factory=list, max_length=20)
    street: str | None = Field(default=None, max_length=256)
    postal_code: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=128)
    country_code: str = Field(default="DE", min_length=2, max_length=2)
    payment_terms: str | None = Field(default=None, max_length=512)
    delivery_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = Field(default=None, max_length=4000)
    relationship_type: str | None = Field(
        default=None,
        pattern="^(subcontracting_partner|supplier|competitor)$",
    )
    is_active: bool = True
    contacts: list[SupplierContactPayload] = Field(default_factory=list)

    @field_validator("country_code")
    @classmethod
    def _upper_country(cls, value: str) -> str:
        return value.upper()

    @field_validator("product_categories")
    @classmethod
    def _clean_product_categories(cls, values: list[str]) -> list[str]:
        try:
            cleaned = list(normalize_categories(values))
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if len(cleaned) > 20:
            raise ValueError("at most 20 product categories are allowed")
        return cleaned

    @model_validator(mode="after")
    def _single_primary_contact(self) -> SupplierPayload:
        if sum(1 for contact in self.contacts if contact.is_primary) > 1:
            raise ValueError("only one supplier contact can be primary")
        if self.contacts and not any(contact.is_primary for contact in self.contacts):
            self.contacts[0].is_primary = True
        return self


class CustomerPayload(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    legal_name: str | None = Field(default=None, max_length=256)
    street: str = Field(min_length=1, max_length=256)
    postal_code: str = Field(min_length=1, max_length=32)
    city: str = Field(min_length=1, max_length=128)
    country_code: str = Field(default="DE", min_length=2, max_length=2)
    vat_id: str | None = Field(default=None, max_length=32)
    leitweg_id: str | None = Field(default=None, max_length=46)
    payment_terms: str | None = Field(default=None, max_length=512)
    contact_name: str | None = Field(default=None, max_length=256)
    contact_email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=4000)
    is_active: bool = True

    @field_validator("country_code")
    @classmethod
    def _upper_country(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def _validate_leitweg(self) -> CustomerPayload:
        if self.leitweg_id is not None:
            reference = self.leitweg_id.strip()
            if reference and not 5 <= len(reference) <= 46:
                raise ValueError("the Leitweg-ID must be 5 to 46 characters")
            self.leitweg_id = reference or None
        return self


class WorkerScrapeTriggerPayload(BaseModel):
    """Admin request to launch one scrape worker process."""

    portal: str = Field(default="all", min_length=1, max_length=64)
    max_pages: int | None = Field(default=1, ge=1, le=5)
    source_ids: list[str] = Field(default_factory=list)
    source_domains: list[str] = Field(default_factory=list)
    source_groups: list[str] = Field(default_factory=list)
    include_unverified: bool = False
    cpv_categories: list[str] = Field(default_factory=list)
    cpv_codes: list[str] = Field(default_factory=list)
    cpv_select_all: bool | None = None

    @field_validator(
        "source_ids",
        "source_domains",
        "source_groups",
        "cpv_categories",
        "cpv_codes",
    )
    @classmethod
    def _clean_filter_values(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            text = item.strip()
            if text and text not in cleaned:
                cleaned.append(text)
        if len(cleaned) > 50:
            raise ValueError("at most 50 filter values are allowed")
        return cleaned


class WorkerIngestionTriggerPayload(BaseModel):
    """Admin request to drain a bounded batch of ingestion jobs."""

    limit: int = Field(default=10, ge=1, le=50)


class PrivateDiscoveryPayload(BaseModel):
    """CPV-driven private-sector discovery request."""

    select_all: bool = True
    cpv_categories: list[str] = Field(default_factory=list)
    cpv_codes: list[str] = Field(default_factory=list)
    record_type: Literal[
        "all",
        "private_rfp",
        "private_supplier",
        "corporate_buyer_portal",
    ] = "all"
    bundesland: str | None = Field(default=None, max_length=64)
    keyword: str | None = Field(default=None, max_length=200)
    max_results: int | None = Field(default=None, ge=1, le=50)
    include_sources: bool = True


class PrivateSourcePayload(BaseModel):
    """Operator-added private portal/RFQ/supplier URL to fetch directly."""

    url: str = Field(min_length=4, max_length=1000)
    record_type: Literal[
        "private_rfp",
        "private_supplier",
        "corporate_buyer_portal",
    ] = "corporate_buyer_portal"
    name: str | None = Field(default=None, max_length=256)
    cpv_categories: list[str] = Field(default_factory=list, max_length=7)
    cpv_codes: list[str] = Field(default_factory=list, max_length=49)
    bundesland: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=2000)


class PrivateSourceStatusPayload(BaseModel):
    enabled: bool


class PrivateSourceFetchPayload(BaseModel):
    source_ids: list[UUID] = Field(default_factory=list, max_length=100)


class PrivateOutreachGeneratePayload(BaseModel):
    language: Literal["de", "de_en"] = "de"
    save_to_zoho: bool = False


class PrivateOutreachSavePayload(BaseModel):
    recipient_email: EmailStr | None = None
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=20000)
    language: Literal["de", "de_en"] = "de"
    status: Literal["draft", "pending_review"] = "pending_review"
    save_to_zoho: bool = False


class PrivateStatusPayload(BaseModel):
    status: Literal["new", "reviewed", "contacted", "promoted", "archived"]


class PrivateQualifyPayload(BaseModel):
    """Batch Go/No-Go re-evaluation request for private-sector leads."""

    opportunity_ids: list[UUID] = Field(default_factory=list, max_length=500)
    force: bool = False
    limit: int | None = Field(default=None, ge=1, le=2000)


class MatchPayload(BaseModel):
    query_embedding: list[float] | None = None
    limit: int = Field(default=5, ge=1, le=50)


class PricePayload(BaseModel):
    supplier_quotes: list[dict[str, Any]] = Field(min_length=1)
    offer_request: OfferRequestPayload


class WorkflowPayload(PricePayload):
    offer: dict[str, Any] | None = None
    export_path: str | None = None


class RFQSupplier(BaseModel):
    """One supplier contact targeted by an RFQ dispatch."""

    supplier_id: UUID | None = None
    name: str = Field(min_length=1, max_length=256)
    email: EmailStr
    contact_name: str | None = Field(default=None, max_length=256)


class RFQDispatchPayload(BaseModel):
    tender_id: UUID | None = None
    private_purchase_id: UUID | None = None
    suppliers: list[RFQSupplier] = Field(min_length=1, max_length=200)
    response_deadline: AwareDatetime | None = None
    notes: str | None = Field(default=None, max_length=4000)
    transport: Literal["auto", "n8n", "smtp", "zoho_oauth"] = "auto"

    @model_validator(mode="after")
    def _validate_target(self) -> RFQDispatchPayload:
        if (self.tender_id is None) == (self.private_purchase_id is None):
            raise ValueError("exactly one of tender_id or private_purchase_id is required")
        return self


class SupplierQuoteCallbackPayload(BaseModel):
    """n8n callback envelope containing one or more canonical supplier quotes."""

    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    quotes: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class ManualTenderPositionPayload(BaseModel):
    """One position in a manually created tender or converted private RFQ."""

    pos_nr: str = Field(min_length=1, max_length=64)
    short_text: str = Field(min_length=1, max_length=512)
    long_text: str | None = Field(default=None, max_length=16_000)
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: str = Field(default="STUECK", min_length=1, max_length=64)
    cpv_code: str | None = Field(default=None, max_length=32)

    @field_validator("pos_nr", "short_text", "unit", mode="before")
    @classmethod
    def _strip_required(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("long_text", "cpv_code", mode="before")
    @classmethod
    def _strip_optional(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


class ManualTenderCreatePayload(BaseModel):
    """Create a manual tender or private-sector inquiry without file upload."""

    title: str = Field(min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=16_000)
    buyer_name: str = Field(min_length=1, max_length=256)
    buyer_email: EmailStr | None = None
    tender_number: str | None = Field(default=None, max_length=64)
    source_portal: Literal["MANUAL", "PRIVATE_SECTOR"] = "MANUAL"
    deadline_at: datetime | None = None
    cpv_codes: list[str] = Field(default_factory=list, max_length=50)
    bundesland: str | None = Field(default=None, max_length=64)
    owner_id: str | None = Field(default=None, max_length=128)
    vat_rate: Decimal = Field(default=Decimal("0.19"), ge=0, le=1, max_digits=6, decimal_places=4)
    currency: Currency = Currency.EUR
    positions: list[ManualTenderPositionPayload] = Field(min_length=1, max_length=500)

    @field_validator("title", "buyer_name", mode="before")
    @classmethod
    def _strip_required_fields(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("description", "tender_number", "bundesland", "owner_id", mode="before")
    @classmethod
    def _strip_optional_fields(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @model_validator(mode="after")
    def _validate_position_numbers(self) -> ManualTenderCreatePayload:
        numbers = [pos.pos_nr for pos in self.positions]
        if len(numbers) != len(set(numbers)):
            raise ValueError("pos_nr values must be unique")
        return self


class ConvertPrivateToTenderPayload(BaseModel):
    """Optional overrides when converting a private-sector lead into a Tender."""

    title: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=16_000)
    buyer_name: str | None = Field(default=None, max_length=256)
    buyer_email: EmailStr | None = None
    deadline_at: datetime | None = None
    cpv_codes: list[str] | None = Field(default=None, max_length=50)
    bundesland: str | None = Field(default=None, max_length=64)
    owner_id: str | None = Field(default=None, max_length=128)
    positions: list[ManualTenderPositionPayload] | None = Field(default=None, max_length=500)

    @field_validator("title", "description", "buyer_name", "bundesland", "owner_id", mode="before")
    @classmethod
    def _strip_optional_overrides(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @model_validator(mode="after")
    def _validate_positions(self) -> ConvertPrivateToTenderPayload:
        if self.positions is not None:
            numbers = [pos.pos_nr for pos in self.positions]
            if len(numbers) != len(set(numbers)):
                raise ValueError("pos_nr values must be unique")
        return self


class ManualSupplierQuoteTierPayload(BaseModel):
    """One volume tier on a manually entered supplier quote line."""

    min_quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit_price_net: Decimal = Field(gt=0, max_digits=18, decimal_places=4)


class ManualSupplierQuoteLinePayload(BaseModel):
    line_number: int = Field(ge=1)
    description: str = Field(min_length=1, max_length=512)
    tender_item_id: UUID
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: UnitOfMeasure
    unit_price_net: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    moq: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=4)
    pack_size: int | None = Field(default=None, gt=0, le=1_000_000)
    delivery_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = Field(default=None, max_length=4000)
    volume_tiers: list[ManualSupplierQuoteTierPayload] = Field(default_factory=list, max_length=50)
    attributes: dict[str, Any] = Field(default_factory=dict)

    @field_validator("attributes")
    @classmethod
    def _validate_attributes(cls, value: dict[str, Any]) -> dict[str, Any]:
        return normalize_packaging_attributes(value)

    @model_validator(mode="after")
    def _validate_volume_tiers(self) -> ManualSupplierQuoteLinePayload:
        previous = Decimal(0)
        for tier in self.volume_tiers:
            if tier.min_quantity <= previous:
                raise ValueError("volume tier min_quantity values must be strictly increasing and unique")
            if tier.unit_price_net <= 0:
                raise ValueError("volume tier unit_price_net must be positive")
            previous = tier.min_quantity
        return self


class ManualSupplierQuotePayload(BaseModel):
    """Dashboard-created supplier quote bound to a tender."""

    tender_id: UUID
    supplier_name: str = Field(min_length=1, max_length=256)
    supplier_contact_email: EmailStr | None = None
    quote_reference: str = Field(min_length=1, max_length=128)
    valid_until: date | None = None
    payment_terms: str | None = Field(default=None, max_length=256)
    incoterms: str | None = Field(default=None, max_length=32)
    delivery_days: int | None = Field(default=None, ge=0, le=365)
    lines: list[ManualSupplierQuoteLinePayload] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _validate_line_numbers(self) -> ManualSupplierQuotePayload:
        numbers = [line.line_number for line in self.lines]
        if len(numbers) != len(set(numbers)):
            raise ValueError("line_number values must be unique")
        return self


class SupplierQuoteUpdateLinePayload(BaseModel):
    """Editable line on an existing supplier quote."""

    line_number: int = Field(ge=1)
    description: str = Field(min_length=1, max_length=512)
    tender_item_id: UUID | None = None
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: UnitOfMeasure
    unit_price_net: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    moq: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=4)
    pack_size: int | None = Field(default=None, gt=0, le=1_000_000)
    delivery_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = Field(default=None, max_length=4000)
    volume_tiers: list[ManualSupplierQuoteTierPayload] = Field(default_factory=list, max_length=50)
    attributes: dict[str, Any] | None = None

    @field_validator("attributes")
    @classmethod
    def _validate_attributes(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return normalize_packaging_attributes(value)

    @model_validator(mode="after")
    def _validate_volume_tiers(self) -> SupplierQuoteUpdateLinePayload:
        previous = Decimal(0)
        for tier in self.volume_tiers:
            if tier.min_quantity <= previous:
                raise ValueError("volume tier min_quantity values must be strictly increasing and unique")
            if tier.unit_price_net <= 0:
                raise ValueError("volume tier unit_price_net must be positive")
            previous = tier.min_quantity
        return self


class SupplierQuoteUpdatePayload(BaseModel):
    """Editable header fields and optional full line replacement for a supplier quote."""

    supplier_name: str | None = Field(default=None, min_length=1, max_length=256)
    supplier_contact_email: EmailStr | None = None
    quote_reference: str | None = Field(default=None, min_length=1, max_length=128)
    valid_until: date | None = None
    payment_terms: str | None = Field(default=None, max_length=256)
    incoterms: str | None = Field(default=None, max_length=32)
    delivery_days: int | None = Field(default=None, ge=0, le=365)
    currency: Currency | None = None
    notes: str | None = Field(default=None, max_length=4000)
    lines: list[SupplierQuoteUpdateLinePayload] | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def _validate_line_numbers(self) -> SupplierQuoteUpdatePayload:
        if self.lines is not None:
            numbers = [line.line_number for line in self.lines]
            if len(numbers) != len(set(numbers)):
                raise ValueError("line_number values must be unique")
        return self


class SupplierQuoteRejectPayload(BaseModel):
    """Optional reason recorded when rejecting a supplier quote."""

    reason: str | None = Field(default=None, max_length=500)


class OfferLineUpdatePayload(BaseModel):
    """Line-level draft offer edit."""

    line_id: UUID | None = None
    position_number: str | None = Field(default=None, max_length=64)
    margin_rate: Decimal | None = Field(default=None, ge=0, le=5, max_digits=6, decimal_places=4)
    margin_mode: MarginMode | None = None
    discount_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)
    vat_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)
    unit_price_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=4)

    @model_validator(mode="after")
    def _validate_selector(self) -> OfferLineUpdatePayload:
        if self.line_id is None and not (self.position_number or "").strip():
            raise ValueError("each line update needs line_id or position_number")
        if (
            self.margin_mode is MarginMode.GROSS
            and self.margin_rate is not None
            and self.margin_rate >= Decimal("1")
        ):
            raise ValueError("gross margin_rate must be less than 1")
        return self


class OfferLineCreatePayload(BaseModel):
    """New line added while editing a DRAFT offer."""

    position_number: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=512)
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: UnitOfMeasure = UnitOfMeasure.STUECK
    cost_unit_price_net: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    margin_rate: Decimal | None = Field(default=None, ge=0, le=5, max_digits=6, decimal_places=4)
    margin_mode: MarginMode = MarginMode.MARKUP
    discount_rate: Decimal = Field(default=Decimal("0.0000"), ge=0, le=1, max_digits=6, decimal_places=4)
    vat_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)
    unit_price_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)

    @model_validator(mode="after")
    def _validate_gross_margin(self) -> OfferLineCreatePayload:
        if (
            self.margin_mode is MarginMode.GROSS
            and self.margin_rate is not None
            and self.margin_rate >= Decimal("1")
        ):
            raise ValueError("gross margin_rate must be less than 1")
        return self


class OfferUpdatePayload(BaseModel):
    """Editable fields of a DRAFT offer; totals are always recalculated server-side."""

    customer_name: str | None = Field(default=None, min_length=1, max_length=256)
    customer_contact_email: EmailStr | None = None
    valid_until: date | None = None
    freight_flat_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    pallet_unit_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    pallet_count: int | None = Field(default=None, ge=0, le=10_000)
    lines: list[OfferLineUpdatePayload] = Field(default_factory=list, max_length=500)
    add_lines: list[OfferLineCreatePayload] = Field(default_factory=list, max_length=500)
    remove_line_ids: list[UUID] = Field(default_factory=list, max_length=500)
    remove_positions: list[str] = Field(default_factory=list, max_length=500)

    @field_validator("customer_contact_email", mode="before")
    @classmethod
    def _blank_email_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    @model_validator(mode="after")
    def _validate_added_positions(self) -> OfferUpdatePayload:
        positions = [line.position_number.strip() for line in self.add_lines]
        if len(positions) != len(set(positions)):
            raise ValueError("added line positions must be unique")
        return self


class OfferSendPayload(BaseModel):
    """Send an approved Angebot by e-mail or mark an external portal submission."""

    transport: Literal["email", "external"] = "email"
    channel: Literal["auto", "zoho", "smtp"] = "auto"
    to_email: EmailStr | None = None
    cc_emails: list[EmailStr] = Field(default_factory=list, max_length=20)
    subject: str | None = Field(default=None, max_length=256)
    message: str | None = Field(default=None, max_length=8000)


class OfferStatusPayload(BaseModel):
    """Won/Lost/Expired decision for an approved or sent offer."""

    status: Literal["ACCEPTED", "REJECTED", "EXPIRED"]
    note: str | None = Field(default=None, max_length=2000)


class OfferCreateLinePayload(BaseModel):
    """One freely entered line for a standalone DRAFT offer."""

    position_number: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=512)
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: UnitOfMeasure = UnitOfMeasure.STUECK
    cost_unit_price_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    unit_price_net: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    margin_rate: Decimal | None = Field(default=None, ge=0, le=5, max_digits=6, decimal_places=4)
    margin_mode: MarginMode | None = None
    discount_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)
    vat_rate: Decimal | None = Field(default=None, ge=0, le=1, max_digits=6, decimal_places=4)

    @model_validator(mode="after")
    def _validate_price_input(self) -> OfferCreateLinePayload:
        if self.cost_unit_price_net is None and self.unit_price_net is None:
            raise ValueError("each line requires cost_unit_price_net or unit_price_net")
        normalized_position = self.position_number.strip().upper()
        if normalized_position in {"FREIGHT", "PALLET"}:
            raise ValueError(
                f"position_number {self.position_number!r} is reserved for freight/pallet surcharges"
            )
        if (
            self.margin_mode is MarginMode.GROSS
            and self.margin_rate is not None
            and self.margin_rate >= Decimal("1")
        ):
            raise ValueError("gross margin_rate must be less than 1")
        if self.cost_unit_price_net is None and self.discount_rate is not None and self.discount_rate > 0:
            raise ValueError("discount_rate requires cost_unit_price_net on a unit_price_net-only line")
        return self


class OfferCreatePayload(BaseModel):
    """Create a standalone DRAFT offer without a source tender."""

    customer_name: str = Field(min_length=1, max_length=256)
    offer_number: str | None = Field(default=None, max_length=128)
    customer_contact_email: EmailStr | None = None
    customer_reference: str | None = Field(default=None, max_length=128)
    valid_until: date | None = None
    margin_rate: Decimal = Field(default=Decimal("0.15"), ge=0, le=5, max_digits=6, decimal_places=4)
    margin_mode: MarginMode = MarginMode.MARKUP
    discount_rate: Decimal = Field(default=Decimal("0.0000"), ge=0, le=1, max_digits=6, decimal_places=4)
    vat_rate: Decimal = Field(default=Decimal("0.19"), ge=0, le=1, max_digits=6, decimal_places=4)
    freight_flat_net: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=18, decimal_places=2)
    pallet_unit_net: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=18, decimal_places=2)
    pallet_count: int = Field(default=0, ge=0, le=10_000)
    payment_terms: str | None = Field(default=None, max_length=256)
    delivery_terms: str | None = Field(default=None, max_length=256)
    notes: str | None = Field(default=None, max_length=8000)
    lines: list[OfferCreateLinePayload] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _validate_unique_positions(self) -> OfferCreatePayload:
        positions = [line.position_number for line in self.lines]
        if len(positions) != len(set(positions)):
            raise ValueError("position_number values must be unique")
        for line in self.lines:
            if line.position_number.strip().upper() in {"FREIGHT", "PALLET"}:
                raise ValueError(
                    f"position_number {line.position_number!r} is reserved for freight/pallet surcharges"
                )
        if self.margin_mode is MarginMode.GROSS and self.margin_rate >= Decimal("1"):
            raise ValueError("gross margin_rate must be less than 1")
        if self.discount_rate > 0 and any(line.cost_unit_price_net is None for line in self.lines):
            raise ValueError("offer discount_rate requires cost_unit_price_net on unit_price_net-only lines")
        return self


class OfferRevisePayload(BaseModel):
    """Clone an existing offer into a new DRAFT version."""

    offer_number: str | None = Field(default=None, max_length=128)
    valid_until: date | None = None


class OfferRejectPayload(BaseModel):
    """Reject or return a PENDING_APPROVAL offer with a mandatory reason."""

    reason: str = Field(min_length=3, max_length=2000)
    return_to_draft: bool = False


class PurchaseOrderCreatePayload(BaseModel):
    supplier_quote_id: UUID
    customer_offer_id: UUID | None = None
    expected_delivery_date: date | None = None
    notes: str | None = Field(default=None, max_length=4000)


class PurchaseOrderStatusPayload(BaseModel):
    """Move a PO through the procurement state machine."""

    status: PurchaseOrderStatus


class GoodsReceiptLinePayload(BaseModel):
    """Received quantity for one purchase-order line."""

    purchase_order_line_id: UUID
    received_quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)


class GoodsReceiptPayload(BaseModel):
    """Record a (partial) goods receipt / Wareneingang against a sent PO."""

    lines: list[GoodsReceiptLinePayload] = Field(min_length=1, max_length=500)
    delivery_date: date | None = None
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _validate_unique_lines(self) -> GoodsReceiptPayload:
        line_ids = [line.purchase_order_line_id for line in self.lines]
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("each purchase-order line may appear only once per receipt")
        return self


class PurchaseOrderSendPayload(BaseModel):
    """Dispatch a DRAFT purchase order as a branded PDF or record an external send."""

    transport: Literal["email", "external"] = "email"
    channel: Literal["auto", "zoho", "smtp"] = "auto"
    to_email: EmailStr | None = None
    cc_emails: list[EmailStr] = Field(default_factory=list, max_length=20)
    subject: str | None = Field(default=None, max_length=256)
    message: str | None = Field(default=None, max_length=8000)


class SupplierInvoiceResolutionPayload(BaseModel):
    """Approve or reject a supplier-invoice variance with a resolution note."""

    note: str = Field(min_length=3, max_length=2000)


class SupplierInvoiceLinePayload(BaseModel):
    purchase_order_line_id: UUID
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit_price_net: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    description: str | None = Field(default=None, max_length=512)


class SupplierInvoicePayload(BaseModel):
    """Incoming supplier invoice captured against a purchase order."""

    purchase_order_id: UUID
    invoice_number: str = Field(min_length=1, max_length=128)
    invoice_date: date
    delivery_date: date | None = None
    due_date: date | None = None
    total_net: Decimal = Field(ge=0, max_digits=18, decimal_places=2)
    vat_rate: Decimal = Field(default=Decimal("0.1900"), ge=0, le=1, max_digits=6, decimal_places=4)
    notes: str | None = Field(default=None, max_length=4000)
    lines: list[SupplierInvoiceLinePayload] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _validate_lines_and_dates(self) -> SupplierInvoicePayload:
        line_ids = [line.purchase_order_line_id for line in self.lines]
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("each purchase-order line may appear only once")
        if self.due_date is not None and self.due_date < self.invoice_date:
            raise ValueError("due_date must not precede invoice_date")
        return self


class InvoiceBuyerPayload(BaseModel):
    street: str = Field(min_length=1, max_length=256)
    city: str = Field(min_length=1, max_length=128)
    postal_code: str = Field(min_length=1, max_length=32)
    country_code: str = Field(default="DE", min_length=2, max_length=2)
    vat_id: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None


class InvoiceRequestPayload(BaseModel):
    buyer: InvoiceBuyerPayload
    buyer_reference: str | None = Field(default=None, min_length=5, max_length=46)
    due_date: date
    delivery_date: date | None = None
    issue_date: date | None = None
    iban: str | None = Field(default=None, max_length=34)
    payment_terms: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def _validate_invoice_dates(self) -> InvoiceRequestPayload:
        if self.issue_date is not None and self.due_date < self.issue_date:
            raise ValueError("due_date must not precede issue_date")
        return self


class InvoiceStandaloneLinePayload(BaseModel):
    """One explicitly entered invoice line for standalone billing."""

    description: str = Field(min_length=1, max_length=512)
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: UnitOfMeasure = UnitOfMeasure.STUECK
    unit_price_net: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    vat_rate: Decimal = Field(default=Decimal("0.19"), ge=0, le=1, max_digits=6, decimal_places=4)


class InvoiceCreatePayload(InvoiceRequestPayload):
    """Issue an e-invoice from an offer or directly with explicit line items."""

    offer_id: UUID | None = None
    buyer_name: str | None = Field(default=None, max_length=256)
    order_reference: str | None = Field(default=None, max_length=128)
    currency: Currency = Currency.EUR
    lines: list[InvoiceStandaloneLinePayload] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _validate_standalone_fields(self) -> InvoiceCreatePayload:
        if self.offer_id is None:
            if not self.lines:
                raise ValueError("lines are required when creating a standalone invoice")
            if not (self.buyer_name or "").strip():
                raise ValueError("buyer_name is required for a standalone invoice")
        return self


class InvoiceDunningRunPayload(BaseModel):
    """Manual dunning check; dry-run evaluates candidates without sending."""

    dry_run: bool = False


class InvoicePaymentPayload(BaseModel):
    amount: Decimal = Field(gt=0, decimal_places=2)
    reference: str | None = Field(default=None, max_length=128)


class InvoiceCreditPayload(BaseModel):
    amount: Decimal | None = Field(default=None, gt=0, decimal_places=2)
    reason: str = Field(min_length=3, max_length=4000)
    issue_date: date | None = None


class InvoiceCancelPayload(BaseModel):
    reason: str = Field(min_length=3, max_length=512)


class InvoiceEmailPayload(BaseModel):
    recipient: EmailStr | None = None
    channel: Literal["auto", "zoho", "smtp"] = "auto"
    cc_emails: list[EmailStr] = Field(default_factory=list, max_length=20)
    subject: str | None = Field(default=None, max_length=256)
    message: str | None = Field(default=None, max_length=8000)
    body: str | None = Field(default=None, max_length=8000)

    @model_validator(mode="after")
    def _coalesce_body(self) -> InvoiceEmailPayload:
        if self.message is None and self.body is not None:
            self.message = self.body
        return self


class EmailSendPayload(BaseModel):
    """Outbound mail from a connected Zoho account."""

    to_emails: list[EmailStr] = Field(min_length=1, max_length=50)
    cc_emails: list[EmailStr] = Field(default_factory=list, max_length=50)
    subject: str = Field(min_length=1, max_length=500)
    body_text: str = Field(min_length=1, max_length=200_000)
    reply_to_message_id: UUID | None = None
    tender_id: UUID | None = None


class EmailLinkPayload(BaseModel):
    """Attach an unlinked inbound supplier e-mail to a tender."""

    tender_id: UUID


class ApprovalPayload(BaseModel):
    """Unsigned offer submitted for server-side Ed25519 approval.

    The API signs on behalf of the authenticated approver with the custody key,
    so neither a client signature nor an approver name is accepted here.
    """

    offer: dict[str, Any]
    approved_at: datetime | None = None
    owner: str | None = Field(default=None, min_length=1, max_length=128)
    invoice: InvoiceRequestPayload | None = None


class VerifyPayload(BaseModel):
    offer: dict[str, Any]


def parse_supplier_quotes(raw: list[dict[str, Any]]) -> list[SupplierQuote]:
    quotes: list[SupplierQuote] = []
    for item in raw:
        quotes.append(SupplierQuote.model_validate_json(json.dumps(item, default=str)))
    return quotes


def parse_customer_offer(raw: dict[str, Any]) -> CustomerOffer:
    return CustomerOffer.model_validate_json(json.dumps(raw, default=str))
