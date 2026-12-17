"""Phase 2 API payload validation tests (offer editing, pricing, lifecycles)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.api.schemas import (
    InvoiceBuyerPayload,
    InvoiceRequestPayload,
    ManualSupplierQuoteLinePayload,
    ManualSupplierQuoteTierPayload,
    OfferCreateLinePayload,
    OfferCreatePayload,
    OfferLineCreatePayload,
    OfferLinePricingPayload,
    OfferLineUpdatePayload,
    OfferRequestPayload,
    OfferSendPayload,
    OfferStatusPayload,
    OfferUpdatePayload,
    SupplierInvoicePayload,
    SupplierQuoteUpdateLinePayload,
)
from src.models.enums import MarginMode, UnitOfMeasure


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
        attributes={
            "units_per_pack": 10,
            "packs_per_carton": 5,
            "units_per_palette": 500,
            "meters_per_roll": 250,
        },
    )

    assert line.moq == Decimal("50.0000")
    assert line.pack_size == 12
    assert line.attributes == {
        "units_per_pack": 10,
        "packs_per_carton": 5,
        "units_per_palette": 500,
        "meters_per_roll": 250,
    }
    assert [tier.unit_price_net for tier in line.volume_tiers] == [
        Decimal("9.0000"),
        Decimal("8.0000"),
    ]

    update_line = SupplierQuoteUpdateLinePayload(
        line_number=1,
        description="Nitrilhandschuhe Gr. M",
        quantity=Decimal("12.0000"),
        unit=UnitOfMeasure.ROLLE,
        unit_price_net=Decimal("10.0000"),
        attributes={"units_per_pack": 12, "meters_per_roll": 1.5},
    )
    assert update_line.attributes == {"units_per_pack": 12, "meters_per_roll": 1.5}

    with pytest.raises(ValidationError, match="whole number"):
        ManualSupplierQuoteLinePayload(
            line_number=1,
            description="Nitrilhandschuhe Gr. M",
            tender_item_id=uuid4(),
            quantity=Decimal("10.0000"),
            unit=UnitOfMeasure.KARTON,
            unit_price_net=Decimal("10.0000"),
            attributes={"units_per_pack": 2.5},
        )
    with pytest.raises(ValidationError, match="positive number"):
        SupplierQuoteUpdateLinePayload(
            line_number=1,
            description="Nitrilhandschuhe Gr. M",
            quantity=Decimal("12.0000"),
            unit=UnitOfMeasure.ROLLE,
            unit_price_net=Decimal("10.0000"),
            attributes={"meters_per_roll": 0},
        )


def test_offer_payloads_accept_gross_mode_discounts_and_line_add_remove() -> None:
    request = OfferRequestPayload(
        customer_name="Stadt Muster",
        offer_number="AN-2026-4100",
        valid_until=date(2026, 12, 31),
        margin_rate=Decimal("0.2000"),
        margin_mode=MarginMode.GROSS,
        discount_rate=Decimal("0.0500"),
        line_overrides=[
            OfferLinePricingPayload(
                position_number="1.1",
                discount_rate=Decimal("0.1000"),
                margin_mode=MarginMode.GROSS,
            )
        ],
    )
    mapped = request.to_request()
    assert mapped.margin_mode is MarginMode.GROSS
    assert mapped.discount_rate == Decimal("0.0500")
    assert mapped.line_overrides[0].discount_rate == Decimal("0.1000")
    assert mapped.line_overrides[0].margin_mode is MarginMode.GROSS

    update = OfferUpdatePayload(
        lines=[
            OfferLineUpdatePayload(
                position_number="1.1",
                margin_mode=MarginMode.GROSS,
                discount_rate=Decimal("0.1000"),
                unit_price_net=Decimal("12.5000"),
            )
        ],
        add_lines=[
            OfferLineCreatePayload(
                position_number="2.1",
                description="Neue Position",
                quantity=Decimal("2"),
                unit=UnitOfMeasure.PACK,
                cost_unit_price_net=Decimal("5.0000"),
                discount_rate=Decimal("0.1000"),
            )
        ],
        remove_positions=["9.9"],
    )
    assert update.lines[0].margin_mode is MarginMode.GROSS
    assert update.add_lines[0].position_number == "2.1"
    assert update.remove_positions == ["9.9"]

    with pytest.raises(ValidationError, match="unique"):
        OfferUpdatePayload(
            add_lines=[
                OfferLineCreatePayload(
                    position_number="1",
                    description="A",
                    quantity=Decimal("1"),
                    cost_unit_price_net=Decimal("1"),
                ),
                OfferLineCreatePayload(
                    position_number=" 1 ",
                    description="B",
                    quantity=Decimal("1"),
                    cost_unit_price_net=Decimal("1"),
                ),
            ]
        )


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


@pytest.mark.parametrize(
    "tiers",
    [
        [("10", "9.00"), ("10", "8.00")],
        [("20", "9.00"), ("10", "8.00")],
        [("10", "0")],
        [("10", "-1")],
    ],
)
def test_supplier_quote_payloads_reject_invalid_volume_tiers(
    tiers: list[tuple[str, str]],
) -> None:
    tier_payloads = [{"min_quantity": minimum, "unit_price_net": price} for minimum, price in tiers]
    with pytest.raises(ValidationError):
        ManualSupplierQuoteLinePayload.model_validate(
            {
                "line_number": 1,
                "description": "Nitrilhandschuhe",
                "tender_item_id": uuid4(),
                "quantity": "10.0000",
                "unit": UnitOfMeasure.KARTON,
                "unit_price_net": "10.0000",
                "volume_tiers": tier_payloads,
            }
        )
    with pytest.raises(ValidationError):
        SupplierQuoteUpdateLinePayload.model_validate(
            {
                "line_number": 1,
                "description": "Nitrilhandschuhe",
                "quantity": "10.0000",
                "unit": UnitOfMeasure.KARTON,
                "unit_price_net": "10.0000",
                "volume_tiers": tier_payloads,
            }
        )


def test_offer_payloads_reject_gross_margin_at_or_above_100_percent() -> None:
    with pytest.raises(ValidationError, match="gross margin"):
        OfferRequestPayload(
            customer_name="Stadt Muster",
            offer_number="AN-GROSS-1",
            valid_until=date(2026, 12, 31),
            margin_mode=MarginMode.GROSS,
            margin_rate=Decimal("1.0000"),
        )
    with pytest.raises(ValidationError, match="gross margin"):
        OfferLinePricingPayload(
            position_number="1.1",
            margin_mode=MarginMode.GROSS,
            margin_rate=Decimal("1.0000"),
        )
    with pytest.raises(ValidationError, match="gross margin"):
        OfferCreatePayload(
            customer_name="Stadt Muster",
            margin_mode=MarginMode.GROSS,
            margin_rate=Decimal("1.0000"),
            lines=[
                OfferCreateLinePayload(
                    position_number="1",
                    description="Item",
                    quantity=Decimal("1"),
                    cost_unit_price_net=Decimal("10"),
                )
            ],
        )


def test_offer_create_payload_rejects_reserved_surcharge_positions_and_standalone_discount() -> None:
    with pytest.raises(ValidationError, match="reserved"):
        OfferCreatePayload(
            customer_name="Stadt Muster",
            lines=[
                OfferCreateLinePayload(
                    position_number="FREIGHT",
                    description="Freight",
                    quantity=Decimal("1"),
                    unit_price_net=Decimal("10"),
                )
            ],
        )
    with pytest.raises(ValidationError, match="reserved"):
        OfferCreatePayload(
            customer_name="Stadt Muster",
            lines=[
                OfferCreateLinePayload(
                    position_number="pallet",
                    description="Pallet",
                    quantity=Decimal("1"),
                    unit_price_net=Decimal("10"),
                )
            ],
        )
    with pytest.raises(ValidationError, match="discount_rate"):
        OfferCreatePayload(
            customer_name="Stadt Muster",
            discount_rate=Decimal("0.1000"),
            lines=[
                OfferCreateLinePayload(
                    position_number="1",
                    description="Item",
                    quantity=Decimal("1"),
                    unit_price_net=Decimal("10"),
                )
            ],
        )
    with pytest.raises(ValidationError, match="discount_rate"):
        OfferCreateLinePayload(
            position_number="1",
            description="Item",
            quantity=Decimal("1"),
            unit_price_net=Decimal("10"),
            discount_rate=Decimal("0.1000"),
        )


def test_offer_line_create_accepts_unit_price_net_and_update_blank_email_clears() -> None:
    line = OfferLineCreatePayload(
        position_number="2.1",
        description="New line",
        quantity=Decimal("2"),
        cost_unit_price_net=Decimal("150"),
        unit_price_net=Decimal("175"),
        discount_rate=Decimal("0.1000"),
    )
    assert line.unit_price_net == Decimal("175")
    update = OfferUpdatePayload.model_validate({"customer_contact_email": "   "})
    assert "customer_contact_email" in update.model_fields_set
    assert update.customer_contact_email is None


def test_invoice_and_supplier_invoice_date_validation() -> None:
    buyer = InvoiceBuyerPayload(
        street="Hauptstr. 1",
        city="Berlin",
        postal_code="10115",
    )
    with pytest.raises(ValidationError, match="due_date"):
        InvoiceRequestPayload(
            buyer=buyer,
            due_date=date(2026, 3, 1),
            issue_date=date(2026, 3, 2),
        )
    valid = InvoiceRequestPayload(
        buyer=buyer,
        due_date=date(2026, 3, 2),
        issue_date=date(2026, 3, 1),
    )
    assert valid.issue_date == date(2026, 3, 1)

    supplier_invoice = SupplierInvoicePayload(
        purchase_order_id=uuid4(),
        invoice_number="SUP-1",
        invoice_date=date(2026, 3, 10),
        delivery_date=date(2026, 3, 3),
        due_date=date(2026, 4, 9),
        total_net=Decimal("100.00"),
    )
    assert supplier_invoice.delivery_date == date(2026, 3, 3)
