"""Deterministic domain services (pricing, matching and approval)."""

from __future__ import annotations

from src.services.approval_service import (
    ApprovalError,
    ApprovalService,
    approval_payload,
    approval_payload_hash,
    approve_offer,
    generate_keypair,
    sign_offer,
    verify_offer_signature,
)
from src.services.matching_service import (
    CatalogCandidate,
    HybridMatchingService,
    MatchingError,
    MatchingService,
    MatchResult,
    candidate_from_orm,
    cosine_similarity,
    lexical_similarity,
)
from src.services.pricing_service import (
    OfferPricing,
    PricedLine,
    PricingError,
    PricingService,
    apply_discount_rate,
    calculate_unit_price,
    combine_discount_rates,
    round_quantity,
    select_tier_price,
)
from src.services.unit_converter import (
    ConversionResult,
    UnitConversionError,
    UnitConverter,
    conversion_factor,
    convert_line,
    convert_quantity,
    convert_unit_price,
)

__all__ = [
    "ApprovalError",
    "ApprovalService",
    "CatalogCandidate",
    "ConversionResult",
    "HybridMatchingService",
    "MatchResult",
    "MatchingError",
    "MatchingService",
    "OfferPricing",
    "PricedLine",
    "PricingError",
    "PricingService",
    "UnitConversionError",
    "UnitConverter",
    "approval_payload",
    "approval_payload_hash",
    "approve_offer",
    "apply_discount_rate",
    "calculate_unit_price",
    "candidate_from_orm",
    "combine_discount_rates",
    "conversion_factor",
    "convert_line",
    "convert_quantity",
    "convert_unit_price",
    "cosine_similarity",
    "generate_keypair",
    "lexical_similarity",
    "round_quantity",
    "select_tier_price",
    "sign_offer",
    "verify_offer_signature",
]
