"""State and dependency context for the LangGraph tender workflow."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Protocol, TypedDict
from uuid import UUID

from src.models.enums import MarginMode
from src.models.schemas import CustomerOffer, SupplierQuote, Tender
from src.services.approval_service import ApprovalService
from src.services.matching_service import CatalogCandidate, HybridMatchingService, MatchResult
from src.services.pricing_service import PricingService
from src.services.unit_converter import UnitConverter

__all__ = [
    "AgentContext",
    "AgentState",
    "AgentStatus",
    "ItemSpecExtractor",
    "LinePricingOverride",
    "OfferRequest",
    "initial_state",
]


class ItemSpecExtractor(Protocol):
    """Minimal protocol for an LLM-backed item-spec extractor."""

    def extract_item_specs(self, text: str) -> Any: ...


class AgentStatus:
    """Status values used by the graph (plain constants keep state serializable)."""

    NEW = "new"
    TRIAGE_REJECTED = "triage_rejected"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    EXPORTED = "exported"
    APPROVAL_INVALID = "approval_invalid"
    FAILED = "failed"


class AgentState(TypedDict, total=False):
    tender: Tender
    supplier_quotes: list[SupplierQuote]
    catalog: list[CatalogCandidate]
    offer_request: OfferRequest
    matches: dict[str, list[MatchResult]]
    triage: dict[str, Any]
    offer: CustomerOffer | None
    status: str
    errors: list[str]
    warnings: list[str]
    gaeb_document: Any
    export_path: str | None
    exported_path: str | None
    pricing_previews: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class LinePricingOverride:
    """Optional per-position margin/VAT/quantity/discount override for offer pricing."""

    tender_item_id: UUID | None = None
    position_number: str | None = None
    margin_rate: Decimal | None = None
    vat_rate: Decimal | None = None
    quantity: Decimal | None = None
    margin_mode: MarginMode | None = None
    discount_rate: Decimal | None = None


@dataclass(frozen=True, slots=True)
class OfferRequest:
    """Customer/offer metadata supplied by the caller."""

    customer_name: str
    offer_number: str
    valid_until: date
    margin_rate: Decimal = Decimal("0.15")
    vat_rate: Decimal = Decimal("0.19")
    customer_contact_email: str | None = None
    freight_flat_net: Decimal = Decimal("0.00")
    pallet_unit_net: Decimal = Decimal("0.00")
    pallet_count: int = 0
    round_to_moq: bool = False
    margin_mode: MarginMode = MarginMode.MARKUP
    discount_rate: Decimal = Decimal("0.0000")
    line_overrides: tuple[LinePricingOverride, ...] = ()


@dataclass(frozen=True)
class AgentContext:
    """Injected services; tests replace the LLM and approval key."""

    approval: ApprovalService
    pricing: PricingService = field(default_factory=PricingService)
    matcher: HybridMatchingService = field(default_factory=HybridMatchingService)
    converter: UnitConverter = field(default_factory=UnitConverter)
    llm: ItemSpecExtractor | None = None


def initial_state(
    *,
    tender: Tender,
    supplier_quotes: list[SupplierQuote],
    catalog: list[CatalogCandidate] | None = None,
    request: OfferRequest,
    offer: CustomerOffer | None = None,
    gaeb_document: Any = None,
    export_path: str | None = None,
) -> AgentState:
    state: AgentState = {
        "tender": tender,
        "supplier_quotes": supplier_quotes,
        "catalog": catalog or [],
        "offer_request": request,
        "status": AgentStatus.NEW,
        "errors": [],
        "warnings": [],
        "gaeb_document": gaeb_document,
        "export_path": export_path,
        "pricing_previews": [],
    }
    if offer is not None:
        state["offer"] = offer
    return state
