"""Draft-offer totals created from supplier e-mails."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from src.services.email_quote_drafts import _totals


def test_vat_is_grouped_by_rate_like_the_offer_schema() -> None:
    # Summing per-line VAT gives 19.01 + 19.01 = 38.02, while the strict
    # CustomerOffer schema rounds the aggregated 200.06 base once (38.01).
    lines = [
        SimpleNamespace(total_net=Decimal("100.03"), vat_rate=Decimal("0.19")),
        SimpleNamespace(total_net=Decimal("100.03"), vat_rate=Decimal("0.19")),
    ]

    total_net, total_vat, total_gross = _totals(lines)  # type: ignore[arg-type]

    assert total_net == Decimal("200.06")
    assert total_vat == Decimal("38.01")
    assert total_gross == Decimal("238.07")


def test_vat_is_grouped_across_multiple_rates() -> None:
    lines = [
        SimpleNamespace(total_net=Decimal("100.03"), vat_rate=Decimal("0.19")),
        SimpleNamespace(total_net=Decimal("50.00"), vat_rate=Decimal("0.07")),
    ]

    total_net, total_vat, total_gross = _totals(lines)  # type: ignore[arg-type]

    assert total_net == Decimal("150.03")
    assert total_vat == Decimal("22.51")
    assert total_gross == Decimal("172.54")
