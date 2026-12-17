"""Phase 6 GAEB surcharge export and audit chain verification tests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from src.models.enums import CustomerOfferStatus, UnitOfMeasure
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.parsers.gaeb_parser import parse_gaeb, write_x84
from src.services.approval_service import ApprovalService, generate_keypair, sign_offer

pygaeb = pytest.importorskip("pygaeb")

from pygaeb import ExchangePhase, GAEBParser, GAEBWriter  # noqa: E402
from pygaeb.builder import BoQBuilder  # noqa: E402

PRIVATE_KEY, PUBLIC_KEY = generate_keypair()


def _x83(path: Path) -> Path:
    builder = BoQBuilder(phase="X83")
    builder.project(
        project_name="Phase 6",
        client="Stadt Muster",
        award_no="T-P6-1",
        currency="EUR",
        description="Test",
    )
    lot = builder.add_lot("1", "Los 1")
    category = lot.add_category("1", "Reinigung")
    category.add_item(
        oz="1.1",
        short_text="Nitrilhandschuhe",
        qty=Decimal("10"),
        unit="Stk",
    )
    document = builder.build()
    GAEBWriter.write(document, path, phase=ExchangePhase.X83)
    return path


def _line(position: str, *, cost: str, quantity: str = "10") -> CustomerOfferLine:
    cost_value = Decimal(cost)
    price = q4(cost_value * Decimal("1.10"))
    return CustomerOfferLine(
        position_number=position,
        description="Nitrilhandschuhe" if position == "1.1" else "Fracht / Freight",
        quantity=Decimal(quantity),
        unit=UnitOfMeasure.STUECK,
        cost_unit_price_net=cost_value,
        margin_rate=Decimal("0.10"),
        unit_price_net=price,
        total_net=q2(Decimal(quantity) * price),
        vat_rate=Decimal("0.19"),
    )


def _signed_offer(lines: list[CustomerOfferLine]) -> CustomerOffer:
    net = q2(sum((line.total_net for line in lines), Decimal("0.00")))
    vat = q2(net * Decimal("0.19"))
    draft = CustomerOffer(
        offer_number="AN-P6-GAEB",
        customer_name="Stadt Muster",
        status=CustomerOfferStatus.DRAFT,
        lines=lines,
        margin_rate=Decimal("0.10"),
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2099, 12, 31),
    )
    return sign_offer(
        draft,
        PRIVATE_KEY,
        approver="C. Mueller",
        approved_at=datetime(2026, 1, 15, 9, 0, tzinfo=UTC),
    )


def test_x84_export_includes_freight_and_pallet_surcharges(workspace_tmp: Path) -> None:
    path = _x83(workspace_tmp / "tender.X83")
    parsed = parse_gaeb(path)
    offer = _signed_offer(
        [
            _line("1.1", cost="10.00"),
            _line("FREIGHT", cost="25.00", quantity="1"),
            _line("PALLET", cost="5.00", quantity="2"),
        ]
    )
    output = workspace_tmp / "bid.x84"
    write_x84(
        parsed.document,
        offer,
        output,
        approval_service=ApprovalService(PUBLIC_KEY),
    )
    written = GAEBParser.parse(output)
    assert written.grand_total == offer.total_net
    items = list(written.iter_items())
    assert any(item.oz.startswith("ZFRACHT") for item in items)
    assert any(item.oz.startswith("ZPALETT") for item in items)


def test_x84_export_prices_duplicate_positions_across_lots_by_tender_item(
    workspace_tmp: Path,
) -> None:
    source = workspace_tmp / "multi-lot.X83"
    builder = BoQBuilder(phase="X83")
    builder.project(
        project_name="Multi lot",
        client="Stadt Muster",
        award_no="T-P6-MULTI",
        currency="EUR",
        description="Multi lot",
    )
    for lot_number in ("1", "2"):
        lot = builder.add_lot(lot_number, f"Los {lot_number}")
        category = lot.add_category(lot_number, "Reinigung")
        category.add_item(
            oz="1.1",
            short_text="Nitrilhandschuhe",
            qty=Decimal("10"),
            unit="Stk",
        )
    GAEBWriter.write(builder.build(), source, phase=ExchangePhase.X83)
    parsed = parse_gaeb(source)
    assert [item.lot for item in parsed.tender.items] == ["Los 1", "Los 2"]
    first, second = parsed.tender.items
    first_line = _line("1.1 [Los 1]", cost="10.00").model_copy(update={"tender_item_id": first.id})
    second_line = _line("1.1 [Los 2]", cost="20.00").model_copy(update={"tender_item_id": second.id})
    offer = _signed_offer([first_line, second_line])
    output = workspace_tmp / "multi-lot.x84"
    write_x84(
        parsed.document,
        offer,
        output,
        approval_service=ApprovalService(PUBLIC_KEY),
        tender=parsed.tender,
    )
    written = GAEBParser.parse(output)
    prices = sorted(item.unit_price for item in written.iter_items())
    assert prices == [Decimal("11.0000"), Decimal("22.0000")]
    assert written.grand_total == offer.total_net


def test_audit_verify_chain_recomputes_hashes() -> None:
    from src.services.audit_service import audit_entry_hash

    occurred = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
    first_hash = audit_entry_hash(
        occurred_at=occurred,
        event_type="OFFER_CREATED",
        actor="sales-a",
        entity_type="customer_offer",
        entity_id="offer-1",
        payload={"offer_number": "AN-1"},
        prev_hash=None,
    )
    second_hash = audit_entry_hash(
        occurred_at=occurred,
        event_type="OFFER_REVISED",
        actor="sales-a",
        entity_type="customer_offer",
        entity_id="offer-2",
        payload={"version": 2},
        prev_hash=first_hash,
    )
    assert first_hash != second_hash
    assert len(second_hash) == 64
