"""Deterministic DRAFT offer editing tests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from src.models.enums import CustomerOfferStatus, MarginMode, UnitOfMeasure
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.services.offer_editing import (
    OfferEditError,
    OfferLineCreate,
    OfferLineEdit,
    edit_draft_offer,
)

EARLIER = datetime(2020, 1, 1, tzinfo=UTC)


def make_line(
    *,
    position: str = "1.1",
    description: str = "Nitrilhandschuhe blau Gr. M",
    quantity: str = "10.0000",
    cost: str = "10.0000",
    margin: str = "0.1500",
    vat: str = "0.1900",
    unit: UnitOfMeasure = UnitOfMeasure.KARTON,
    margin_mode: MarginMode = MarginMode.MARKUP,
    discount: str = "0.0000",
) -> CustomerOfferLine:
    quantity_value = Decimal(quantity)
    cost_value = Decimal(cost)
    margin_value = Decimal(margin)
    discount_value = Decimal(discount)
    base = (
        q4(cost_value / (Decimal(1) - margin_value))
        if margin_mode is MarginMode.GROSS
        else q4(cost_value * (Decimal(1) + margin_value))
    )
    unit_price = q4(base * (Decimal(1) - discount_value))
    return CustomerOfferLine(
        position_number=position,
        description=description,
        quantity=quantity_value,
        unit=unit,
        cost_unit_price_net=cost_value,
        margin_rate=margin_value,
        margin_mode=margin_mode,
        discount_rate=discount_value,
        unit_price_net=unit_price,
        total_net=q2(quantity_value * unit_price),
        vat_rate=Decimal(vat),
    )


def charge_line(kind: str, unit_price: str, quantity: str) -> CustomerOfferLine:
    quantity_value = Decimal(quantity)
    unit_price_value = Decimal(unit_price)
    return CustomerOfferLine(
        position_number=kind,
        description=kind,
        quantity=quantity_value,
        unit=UnitOfMeasure.PALETTE if kind == "PALLET" else UnitOfMeasure.STUECK,
        cost_unit_price_net=unit_price_value,
        margin_rate=Decimal("0.0000"),
        unit_price_net=unit_price_value,
        total_net=q2(quantity_value * unit_price_value),
    )


def make_offer(
    *,
    status: CustomerOfferStatus = CustomerOfferStatus.DRAFT,
    lines: list[CustomerOfferLine] | None = None,
    freight: str | None = None,
    pallet_unit: str | None = None,
    pallet_count: int = 0,
    vat: str = "0.1900",
) -> CustomerOffer:
    offer_lines = list(lines) if lines is not None else [make_line()]
    if freight is not None:
        offer_lines.append(charge_line("FREIGHT", freight, "1"))
    if pallet_unit is not None and pallet_count:
        offer_lines.append(charge_line("PALLET", pallet_unit, str(pallet_count)))
    total_net = q2(sum((line.total_net for line in offer_lines), start=Decimal("0.00")))
    by_rate: dict[Decimal, Decimal] = {}
    for line in offer_lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=Decimal("0.00")))
    return CustomerOffer(
        offer_number="AN-2026-2000",
        customer_name="Stadt Muster",
        customer_contact_email="einkauf@example.com",
        status=status,
        lines=offer_lines,
        margin_rate=Decimal("0.1500"),
        total_net=total_net,
        vat_rate=Decimal(vat),
        total_vat=total_vat,
        total_gross=q2(total_net + total_vat),
        valid_until=date(2026, 12, 31),
        updated_at=EARLIER,
    )


def test_edit_updates_customer_quantity_margin_and_totals() -> None:
    offer = make_offer()

    updated = edit_draft_offer(
        offer,
        customer_name="  Neue Stadt  ",
        valid_until=date(2027, 1, 31),
        lines=[OfferLineEdit(position_number="1.1", quantity=Decimal("20"), margin_rate=Decimal("0.25"))],
    )

    line = updated.lines[0]
    assert updated.customer_name == "Neue Stadt"
    assert updated.valid_until == date(2027, 1, 31)
    assert line.quantity == Decimal("20.0000")
    assert line.margin_rate == Decimal("0.2500")
    assert line.unit_price_net == Decimal("12.5000")
    assert line.total_net == Decimal("250.00")
    assert updated.total_net == Decimal("250.00")
    assert updated.total_vat == Decimal("47.50")
    assert updated.total_gross == Decimal("297.50")
    assert updated.updated_at > EARLIER
    assert offer.total_net == Decimal("115.00")  # the source offer stays untouched


def test_edit_updates_the_line_by_id() -> None:
    offer = make_offer()
    target = offer.lines[0].id

    updated = edit_draft_offer(
        offer,
        lines=[OfferLineEdit(line_id=target, quantity=Decimal("5"))],
    )

    assert updated.lines[0].id == target
    assert updated.total_net == Decimal("57.50")


def test_edit_derives_margin_from_a_unit_price() -> None:
    offer = make_offer()

    updated = edit_draft_offer(
        offer,
        lines=[OfferLineEdit(position_number="1.1", unit_price_net=Decimal("12.0000"))],
    )

    assert updated.lines[0].margin_rate == Decimal("0.2000")
    assert updated.lines[0].unit_price_net == Decimal("12.0000")
    assert updated.total_net == Decimal("120.00")


def test_edit_accepts_a_consistent_margin_and_unit_price() -> None:
    offer = make_offer()

    updated = edit_draft_offer(
        offer,
        lines=[
            OfferLineEdit(
                position_number="1.1",
                margin_rate=Decimal("0.2000"),
                unit_price_net=Decimal("12.0000"),
            )
        ],
    )

    assert updated.lines[0].margin_rate == Decimal("0.2000")


def test_edit_rejects_an_inconsistent_unit_price() -> None:
    offer = make_offer()

    with pytest.raises(OfferEditError, match=r"cost\*\(1\+margin\)"):
        edit_draft_offer(
            offer,
            lines=[
                OfferLineEdit(
                    position_number="1.1",
                    margin_rate=Decimal("0.1000"),
                    unit_price_net=Decimal("99.0000"),
                )
            ],
        )


def test_edit_zero_cost_lines_only_accept_a_zero_price() -> None:
    offer = make_offer(lines=[make_line(cost="0.0000", margin="0.0000")])

    zero = edit_draft_offer(
        offer,
        lines=[OfferLineEdit(position_number="1.1", unit_price_net=Decimal("0"))],
    )
    assert zero.lines[0].margin_rate == Decimal("0.0000")

    with pytest.raises(OfferEditError, match="zero cost"):
        edit_draft_offer(
            offer,
            lines=[OfferLineEdit(position_number="1.1", unit_price_net=Decimal("1.00"))],
        )


def test_edit_changes_the_line_vat_rate_and_totals() -> None:
    offer = make_offer()

    updated = edit_draft_offer(
        offer,
        lines=[OfferLineEdit(position_number="1.1", vat_rate=Decimal("0.0700"))],
    )

    assert updated.lines[0].vat_rate == Decimal("0.0700")
    assert updated.total_net == Decimal("115.00")
    assert updated.total_vat == Decimal("8.05")
    assert updated.total_gross == Decimal("123.05")


def test_edit_rebuilds_freight_and_pallet_charges() -> None:
    offer = make_offer(freight="25.00", pallet_unit="5.00", pallet_count=2)
    assert offer.total_net == Decimal("150.00")

    updated = edit_draft_offer(
        offer,
        freight_flat_net=Decimal("40.00"),
        pallet_unit_net=Decimal("6.00"),
        pallet_count=3,
    )

    by_position = {line.position_number: line for line in updated.lines}
    assert set(by_position) == {"1.1", "FREIGHT", "PALLET"}
    assert by_position["FREIGHT"].unit_price_net == Decimal("40.00")
    assert by_position["FREIGHT"].total_net == Decimal("40.00")
    assert by_position["FREIGHT"].margin_rate == Decimal("0.0000")
    assert by_position["PALLET"].quantity == Decimal("3")
    assert by_position["PALLET"].unit_price_net == Decimal("6.00")
    assert by_position["PALLET"].total_net == Decimal("18.00")
    assert updated.total_net == Decimal("173.00")
    assert updated.total_vat == Decimal("32.87")
    assert updated.total_gross == Decimal("205.87")


def test_edit_removes_charges_when_zeroed() -> None:
    offer = make_offer(freight="25.00", pallet_unit="5.00", pallet_count=2)

    updated = edit_draft_offer(
        offer,
        freight_flat_net=Decimal("0.00"),
        pallet_unit_net=Decimal("0.00"),
        pallet_count=0,
    )

    assert [line.position_number for line in updated.lines] == ["1.1"]
    assert updated.total_net == Decimal("115.00")


def test_edit_rejects_negative_charge_values() -> None:
    offer = make_offer()

    with pytest.raises(OfferEditError, match="negative"):
        edit_draft_offer(offer, freight_flat_net=Decimal("-1.00"))


def test_edit_quantizes_freight_and_pallet_to_two_decimals() -> None:
    offer = make_offer(freight="25.0000", pallet_unit="5.0000", pallet_count=2)

    updated = edit_draft_offer(
        offer,
        freight_flat_net=Decimal("25.555"),
        pallet_unit_net=Decimal("5.555"),
        pallet_count=2,
    )

    by_position = {line.position_number: line for line in updated.lines}
    assert by_position["FREIGHT"].unit_price_net == Decimal("25.56")
    assert by_position["PALLET"].unit_price_net == Decimal("5.56")
    assert by_position["PALLET"].total_net == Decimal("11.12")


def test_edit_normalizes_existing_charge_lines_even_when_charges_are_not_edited() -> None:
    offer = make_offer(freight="25.0050")

    updated = edit_draft_offer(offer, customer_name="Neue Stadt")

    by_position = {line.position_number: line for line in updated.lines}
    assert by_position["FREIGHT"].unit_price_net == Decimal("25.01")
    assert by_position["FREIGHT"].total_net == Decimal("25.01")


def test_edit_rejects_charge_lines_directly() -> None:
    offer = make_offer(freight="25.00")

    with pytest.raises(OfferEditError, match="dedicated fields"):
        edit_draft_offer(
            offer,
            lines=[OfferLineEdit(position_number="FREIGHT", quantity=Decimal("2"))],
        )


def test_edit_rejects_duplicate_and_unknown_line_targets() -> None:
    offer = make_offer()

    with pytest.raises(OfferEditError, match="only be edited once"):
        edit_draft_offer(
            offer,
            lines=[
                OfferLineEdit(position_number="1.1", quantity=Decimal("5")),
                OfferLineEdit(position_number="1.1", quantity=Decimal("6")),
            ],
        )

    with pytest.raises(OfferEditError, match="does not exist"):
        edit_draft_offer(offer, lines=[OfferLineEdit(position_number="9.9")])


def test_edit_refuses_non_draft_offers() -> None:
    approved = make_offer().model_copy(update={"status": CustomerOfferStatus.APPROVED})

    with pytest.raises(OfferEditError, match="only DRAFT offers"):
        edit_draft_offer(approved, customer_name="Changed")


def test_edit_applies_gross_margin_mode_and_discount_to_draft_lines() -> None:
    offer = make_offer(lines=[make_line(cost="100.0000", margin="0.0000")])

    updated = edit_draft_offer(
        offer,
        lines=[
            OfferLineEdit(
                position_number="1.1",
                margin_rate=Decimal("0.2000"),
                margin_mode=MarginMode.GROSS,
                discount_rate=Decimal("0.1000"),
            )
        ],
    )

    line = updated.lines[0]
    assert line.margin_mode is MarginMode.GROSS
    assert line.margin_rate == Decimal("0.2000")
    assert line.discount_rate == Decimal("0.1000")
    assert line.unit_price_net == Decimal("112.5000")
    assert line.total_net == Decimal("1125.00")
    assert updated.total_net == Decimal("1125.00")
    assert updated.total_vat == Decimal("213.75")
    assert updated.total_gross == Decimal("1338.75")


def test_edit_adds_and_removes_draft_lines() -> None:
    offer = make_offer(lines=[make_line(position="1.1"), make_line(position="1.2")])

    added = edit_draft_offer(
        offer,
        add_lines=[
            OfferLineCreate(
                position_number="2.1",
                description="Papierhandtücher",
                quantity=Decimal("5"),
                unit=UnitOfMeasure.PACK,
                cost_unit_price_net=Decimal("20.0000"),
                margin_rate=Decimal("0.2000"),
                vat_rate=Decimal("0.0700"),
            )
        ],
    )

    positions = {line.position_number: line for line in added.lines}
    assert set(positions) == {"1.1", "1.2", "2.1"}
    assert positions["2.1"].unit_price_net == Decimal("24.0000")
    assert positions["2.1"].total_net == Decimal("120.00")
    assert added.total_net == Decimal("350.00")
    assert added.total_vat == Decimal("52.10")  # 43.70 at 19 % + 8.40 at 7 %

    updated = edit_draft_offer(
        offer,
        remove_positions=["1.2"],
        add_lines=[
            OfferLineCreate(
                position_number="2.1",
                description="Papierhandtücher",
                quantity=Decimal("5"),
                unit=UnitOfMeasure.PACK,
                cost_unit_price_net=Decimal("20.0000"),
                margin_rate=Decimal("0.2000"),
            )
        ],
    )
    assert {line.position_number for line in updated.lines} == {"1.1", "2.1"}

    removed_by_id = edit_draft_offer(offer, remove_line_ids=[offer.lines[1].id])
    assert [line.position_number for line in removed_by_id.lines] == ["1.1"]

    with pytest.raises(OfferEditError, match="already exists"):
        edit_draft_offer(
            offer,
            add_lines=[
                OfferLineCreate(
                    position_number="1.1",
                    description="Duplicate",
                    quantity=Decimal("1"),
                    unit=UnitOfMeasure.STUECK,
                    cost_unit_price_net=Decimal("1"),
                )
            ],
        )
    with pytest.raises(OfferEditError, match="reserved"):
        edit_draft_offer(
            offer,
            add_lines=[
                OfferLineCreate(
                    position_number="FREIGHT",
                    description="Reserved",
                    quantity=Decimal("1"),
                    unit=UnitOfMeasure.STUECK,
                    cost_unit_price_net=Decimal("1"),
                )
            ],
        )
    with pytest.raises(OfferEditError, match="do not exist"):
        edit_draft_offer(offer, remove_positions=["9.9"])
    with pytest.raises(OfferEditError, match="at least one line"):
        edit_draft_offer(offer, remove_positions=[line.position_number for line in offer.lines])


def test_edit_derives_margin_for_high_value_cost_two_decimal_price() -> None:
    offer = make_offer(lines=[make_line(cost="150.0000", margin="0.0000")])

    updated = edit_draft_offer(
        offer,
        lines=[OfferLineEdit(position_number="1.1", unit_price_net=Decimal("175.00"))],
    )

    line = updated.lines[0]
    assert line.margin_rate == Decimal("0.1667")
    assert line.unit_price_net == Decimal("175.0000")
    assert line.total_net == Decimal("1750.00")


def test_new_line_accepts_typed_unit_price_and_derives_margin() -> None:
    offer = make_offer(lines=[make_line(cost="150.0000", margin="0.0000")])

    updated = edit_draft_offer(
        offer,
        add_lines=[
            OfferLineCreate(
                position_number="2.1",
                description="High value item",
                quantity=Decimal("2"),
                unit=UnitOfMeasure.KARTON,
                cost_unit_price_net=Decimal("150.0000"),
                unit_price_net=Decimal("175.00"),
            )
        ],
    )

    line = next(item for item in updated.lines if item.position_number == "2.1")
    assert line.margin_rate == Decimal("0.1667")
    assert line.unit_price_net == Decimal("175.0000")
    assert line.total_net == Decimal("350.00")


def test_edit_can_clear_customer_contact_email_explicitly() -> None:
    offer = make_offer()
    preserved = edit_draft_offer(offer, customer_name="Stadt Neu")
    assert preserved.customer_contact_email == "einkauf@example.com"

    cleared = edit_draft_offer(
        offer,
        customer_contact_email=None,
    )
    assert cleared.customer_contact_email is None

    blank = edit_draft_offer(offer, customer_contact_email="   ")
    assert blank.customer_contact_email is None
