"""Structured supplier quotation extraction models."""

from __future__ import annotations

from pydantic import BaseModel, Field

__all__ = ["ExtractedQuoteLine", "ExtractedQuoteTier", "ExtractedSupplierQuote"]


class ExtractedQuoteTier(BaseModel):
    min_quantity: str
    unit_price_net: str


class ExtractedQuoteLine(BaseModel):
    position_number: str | None = None
    description: str
    quantity: str | None = None
    unit: str | None = None
    unit_price_net: str | None = None
    total_net: str | None = None
    minimum_order_quantity: str | None = None
    pack_size: int | None = None
    volume_tiers: list[ExtractedQuoteTier] = Field(default_factory=list)
    lead_time_text: str | None = None
    source: str = "email_body"


class ExtractedSupplierQuote(BaseModel):
    line_items: list[ExtractedQuoteLine] = Field(default_factory=list)
    quote_reference: str | None = None
    total_amount_net: str | None = None
    lead_time_days: int | None = None
    lead_time_text: str | None = None
    minimum_order_quantity: str | None = None
    payment_terms: str | None = None
    quotation_validity: str | None = None
    incoterms: str | None = None
    currency: str = "EUR"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source_evidence: list[str] = Field(default_factory=list)
