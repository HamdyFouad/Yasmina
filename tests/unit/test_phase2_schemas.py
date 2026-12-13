"""Phase 2 API payload validation tests (offer editing, pricing, lifecycles)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.api.schemas import (
    ManualSupplierQuoteLinePayload,
    ManualSupplierQuoteTierPayload,
    OfferLinePricingPayload,
    OfferLineUpdatePayload,
    OfferRequestPayload,
    OfferSendPayload,
    OfferStatusPayload,
    OfferUpdatePayload,
)
from src.models.enums import UnitOfMeasure


def test_offer_request_maps_line_overrides_and_moq_rounding() -> None:
    item_id = uuid4()
    payload = OfferRequestPayload(
        customer_name="Stadt Muster",
        offer_number="AN-2026-4000",
        valid_until=date(2026, 12, 31),
        round_to_moq=True,
        line_overrides=[
            OfferLinePricingPayload(
                tender_item_id=item_id,
                margin_rate=Decimal("0.2500"),
                vat_rate=Decimal("0.0700"),
                quantity=Decimal("5.0000"),
            ),
            OfferLinePricingPayload(position_number="  1.2  ", margin_rate=Decimal("0.1000")),
        ],
    )

    request = payload.to_request()

    assert request.round_to_moq is True
    assert request.line_overrides[0].tender_item_id == item_id
    assert request.line_overrides[0].margin_rate == Decimal("0.2500")
    assert request.line_overrides[0].vat_rate == Decimal("0.0700")
    assert request.line_overrides[0].quantity == Decimal("5.0000")
    assert request.line_overrides[1].position_number == "1.2"


def test_offer_request_rejects_duplicate_override_targets() -> None:
    item_id = uuid4()

    with pytest.raises(ValidationError, match="unique positions"):
        OfferRequestPayload(
            customer_name="Stadt Muster",
            offer_number="AN-2026-4001",
            valid_until=date(2026, 12, 31),
            line_overrides=[
                OfferLinePricingPayload(tender_item_id=item_id, margin_rate=Decimal("0.10")),
                OfferLinePricingPayload(tender_item_id=item_id, vat_rate=Decimal("0.07")),
            ],
        )


def test_line_pricing_override_needs_a_selector_and_a_value() -> None:
    with pytest.raises(ValidationError, match="needs tender_item_id or position_number"):
        OfferLinePricingPayload(margin_rate=Decimal("0.10"))

    with pytest.raises(ValidationError, match="needs margin_rate, vat_rate or quantity"):
        OfferLinePricingPayload(position_number="1.1")

    override = OfferLinePricingPayload(position_number="1.1", quantity=Decimal("3"))
    assert override.quantity == Decimal("3")


def test_offer_update_line_needs_a_selector() -> None:
    with pytest.raises(ValidationError, match="needs line_id or position_number"):
        OfferLineUpdatePayload(quantity=Decimal("5"))

    line = OfferLineUpdatePayload(position_number="1.1", margin_rate=Decimal("0.20"))
    assert line.position_number == "1.1"


def test_offer_update_rejects_negative_charges() -> None:
    with pytest.raises(ValidationError):
        OfferUpdatePayload(pallet_count=-1)
    with pytest.raises(ValidationError):
        OfferUpdatePayload(freight_flat_net=Decimal("-0.01"))
    with pytest.raises(ValidationError):
        OfferUpdatePayload(pallet_unit_net=Decimal("-0.01"))


def test_offer_send_payload_defaults_and_transport_validation() -> None:
    payload = OfferSendPayload()

    assert payload.transport == "email"
    assert payload.channel == "auto"
    assert payload.cc_emails == []

    external = OfferSendPayload(transport="external")
    assert external.transport == "external"

    with pytest.raises(ValidationError):
        OfferSendPayload(transport="fax")
    with pytest.raises(ValidationError):
        OfferSendPayload(channel="carrier-pigeon")


def test_offer_status_payload_accepts_only_decisions() -> None:
    assert OfferStatusPayload(status="ACCEPTED").status == "ACCEPTED"
    assert OfferStatusPayload(status="REJECTED").status == "REJECTED"
    assert OfferStatusPayload(status="EXPIRED").status == "EXPIRED"
    with pytest.raises(ValidationError):
        OfferStatusPayload(status="DRAFT")


def test_manual_quote_line_accepts_moq_pack_size_and_volume_tiers() -> None:
    line = ManualSupplierQuoteLinePayload(
        line_number=1,
        description="Nitrilhandschuhe Gr. M",
        tender_item_id=uuid4(),
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        unit_price_net=Decimal("10.0000"),
        moq=Decimal("50.0000"),
        pack_size=12,
        volume_tiers=[
            ManualSupplierQuoteTierPayload(min_quantity=Decimal("50.0000"), unit_price_net=Decimal("9.0000")),
            ManualSupplierQuoteTierPayload(
                min_quantity=Decimal("100.0000"), unit_price_net=Decimal("8.0000")
            ),
        ],
    )

    assert line.moq == Decimal("50.0000")
    assert line.pack_size == 12
    assert [tier.unit_price_net for tier in line.volume_tiers] == [
        Decimal("9.0000"),
        Decimal("8.0000"),
    ]


def test_manual_quote_line_rejects_invalid_tiers_and_pack_sizes() -> None:
    with pytest.raises(ValidationError):
        ManualSupplierQuoteTierPayload(min_quantity=Decimal("0"), unit_price_net=Decimal("9.0000"))
    with pytest.raises(ValidationError):
        ManualSupplierQuoteTierPayload(min_quantity=Decimal("10"), unit_price_net=Decimal("-1.0000"))
    with pytest.raises(ValidationError):
        ManualSupplierQuoteLinePayload(
            line_number=1,
            description="Nitrilhandschuhe Gr. M",
            tender_item_id=uuid4(),
            quantity=Decimal("10.0000"),
            unit=UnitOfMeasure.KARTON,
            unit_price_net=Decimal("10.0000"),
            pack_size=0,
        )
