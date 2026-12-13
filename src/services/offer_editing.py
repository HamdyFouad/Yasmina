"""Deterministic editing of DRAFT customer offers (Angebote)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from src.models.enums import CustomerOfferStatus
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.services.pricing_service import PricingService

__all__ = ["OfferEditError", "OfferLineEdit", "edit_draft_offer"]

_FREIGHT = "FREIGHT"
_PALLET = "PALLET"


class OfferEditError(ValueError):
    """Raised when draft edits would break deterministic pricing rules."""


@dataclass(frozen=True, slots=True)
class OfferLineEdit:
    line_id: UUID | None = None
    position_number: str | None = None
    margin_rate: Decimal | None = None
    vat_rate: Decimal | None = None
    unit_price_net: Decimal | None = None
    quantity: Decimal | None = None


def _charge_values(lines: Sequence[CustomerOfferLine]) -> tuple[Decimal, Decimal, int]:
    freight = next(
        (line.unit_price_net for line in lines if line.position_number == _FREIGHT), Decimal("0.00")
    )
    pallet_line = next((line for line in lines if line.position_number == _PALLET), None)
    pallet_unit = pallet_line.unit_price_net if pallet_line is not None else Decimal("0.00")
    pallet_count = int(pallet_line.quantity) if pallet_line is not None else 0
    return q2(freight), q2(pallet_unit), pallet_count


def _edit_line(line: CustomerOfferLine, edit: OfferLineEdit) -> CustomerOfferLine:
    if line.position_number in {_FREIGHT, _PALLET}:
        raise OfferEditError("freight and pallet surcharges are edited through their dedicated fields")

    quantity = edit.quantity if edit.quantity is not None else line.quantity
    vat_rate = edit.vat_rate if edit.vat_rate is not None else line.vat_rate
    margin = edit.margin_rate if edit.margin_rate is not None else None

    if edit.unit_price_net is not None:
        unit_price = q4(edit.unit_price_net)
        if margin is not None:
            expected = q4(line.cost_unit_price_net * (Decimal(1) + margin))
            if expected != unit_price:
                raise OfferEditError(f"unit price {unit_price} does not equal cost*(1+margin) = {expected}")
        elif line.cost_unit_price_net > 0:
            margin = q4((unit_price / line.cost_unit_price_net) - Decimal(1))
        elif unit_price == 0:
            margin = Decimal("0.0000")
        else:
            raise OfferEditError("cannot derive a margin from a zero cost unit price")
    else:
        margin = margin if margin is not None else line.margin_rate
        unit_price = q4(line.cost_unit_price_net * (Decimal(1) + margin))

    return line.model_copy(
        update={
            "quantity": quantity,
            "vat_rate": vat_rate,
            "margin_rate": margin,
            "unit_price_net": unit_price,
            "total_net": q2(quantity * unit_price),
        }
    )


def edit_draft_offer(
    offer: CustomerOffer,
    *,
    customer_name: str | None = None,
    customer_contact_email: str | None = None,
    valid_until: date | None = None,
    freight_flat_net: Decimal | None = None,
    pallet_unit_net: Decimal | None = None,
    pallet_count: int | None = None,
    lines: Sequence[OfferLineEdit] = (),
) -> CustomerOffer:
    """Apply edits to a DRAFT offer and recalculate all deterministic totals."""

    if offer.status is not CustomerOfferStatus.DRAFT:
        raise OfferEditError(f"only DRAFT offers can be edited; this offer is {offer.status.value}")

    updated_lines = [line.model_copy() for line in offer.lines]
    by_id = {line.id: index for index, line in enumerate(updated_lines)}
    by_position = {line.position_number: index for index, line in enumerate(updated_lines)}
    touched: set[int] = set()
    for edit in lines:
        target: int | None = None
        if edit.line_id is not None:
            target = by_id.get(edit.line_id)
        if target is None and edit.position_number:
            target = by_position.get(edit.position_number)
        if target is None:
            raise OfferEditError(f"offer line {edit.line_id or edit.position_number!r} does not exist")
        if target in touched:
            raise OfferEditError("each offer line may only be edited once per request")
        touched.add(target)
        updated_lines[target] = _edit_line(updated_lines[target], edit)

    current_freight, current_pallet_unit, current_pallet_count = _charge_values(updated_lines)
    freight = current_freight if freight_flat_net is None else q2(freight_flat_net)
    pallet_unit = current_pallet_unit if pallet_unit_net is None else q2(pallet_unit_net)
    pallets = current_pallet_count if pallet_count is None else pallet_count
    if freight < 0 or pallet_unit < 0 or pallets < 0:
        raise OfferEditError("freight and pallet values must not be negative")

    if freight_flat_net is not None or pallet_unit_net is not None or pallet_count is not None:
        updated_lines = [line for line in updated_lines if line.position_number not in {_FREIGHT, _PALLET}]
        charges = PricingService().calculate_charges(
            freight_flat_net=freight,
            pallet_unit_net=pallet_unit,
            pallet_count=pallets,
            vat_rate=offer.vat_rate,
        )
        for charge in charges.charges:
            updated_lines.append(
                CustomerOfferLine(
                    position_number=_FREIGHT if charge.kind == "freight" else _PALLET,
                    description=charge.description,
                    quantity=q4(charge.quantity),
                    unit=charge.unit,
                    cost_unit_price_net=charge.unit_price_net,
                    margin_rate=Decimal("0.0000"),
                    unit_price_net=charge.unit_price_net,
                    total_net=charge.total_net,
                    vat_rate=offer.vat_rate,
                )
            )

    total_net = q2(sum((line.total_net for line in updated_lines), start=Decimal("0.00")))
    by_rate: dict[Decimal, Decimal] = {}
    for line in updated_lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=Decimal("0.00")))
    total_gross = q2(total_net + total_vat)

    data = offer.model_dump()
    data.update(
        {
            "customer_name": (customer_name or offer.customer_name).strip(),
            "customer_contact_email": (
                customer_contact_email if customer_contact_email is not None else offer.customer_contact_email
            ),
            "valid_until": valid_until or offer.valid_until,
            "lines": [line.model_dump() for line in updated_lines],
            "total_net": total_net,
            "total_vat": total_vat,
            "total_gross": total_gross,
            "updated_at": datetime.now(UTC),
        }
    )
    return CustomerOffer.model_validate(data)
