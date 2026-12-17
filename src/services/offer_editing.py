"""Deterministic editing of DRAFT customer offers (Angebote)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from src.models.enums import CustomerOfferStatus, MarginMode, UnitOfMeasure
from src.models.schemas import (
    CustomerOffer,
    CustomerOfferLine,
    q2,
    q4,
    selling_price_tolerance,
)
from src.services.pricing_service import (
    PricingError,
    PricingService,
    apply_discount_rate,
    calculate_unit_price,
)

__all__ = [
    "OfferEditError",
    "OfferLineCreate",
    "OfferLineEdit",
    "edit_draft_offer",
]

_FREIGHT = "FREIGHT"
_PALLET = "PALLET"
_ZERO = Decimal("0.0000")
_ONE = Decimal("1")
_UNSET = object()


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
    margin_mode: MarginMode | None = None
    discount_rate: Decimal | None = None


@dataclass(frozen=True, slots=True)
class OfferLineCreate:
    position_number: str
    description: str
    quantity: Decimal
    unit: UnitOfMeasure
    cost_unit_price_net: Decimal
    margin_rate: Decimal | None = None
    margin_mode: MarginMode = MarginMode.MARKUP
    discount_rate: Decimal = _ZERO
    vat_rate: Decimal | None = None
    unit_price_net: Decimal | None = None
    tender_item_id: UUID | None = None
    supplier_quote_line_id: UUID | None = None


def _charge_values(lines: Sequence[CustomerOfferLine]) -> tuple[Decimal, Decimal, int]:
    freight = next(
        (line.unit_price_net for line in lines if line.position_number == _FREIGHT), Decimal("0.00")
    )
    pallet_line = next((line for line in lines if line.position_number == _PALLET), None)
    pallet_unit = pallet_line.unit_price_net if pallet_line is not None else Decimal("0.00")
    pallet_count = int(pallet_line.quantity) if pallet_line is not None else 0
    return q2(freight), q2(pallet_unit), pallet_count


def _formula_label(mode: MarginMode, discount: Decimal) -> str:
    base = "cost/(1-margin)" if mode is MarginMode.GROSS else "cost*(1+margin)"
    return base if discount == 0 else f"{base}*(1-discount)"


def _expected_unit_price(
    cost: Decimal,
    margin: Decimal,
    mode: MarginMode,
    discount: Decimal,
) -> Decimal:
    base = calculate_unit_price(cost, margin, margin_mode=mode)
    return apply_discount_rate(base, discount)


def _derive_margin_for_cost(
    cost: Decimal,
    *,
    unit_price: Decimal,
    mode: MarginMode,
    discount: Decimal,
) -> Decimal:
    if cost == 0:
        if unit_price == 0:
            return _ZERO
        raise OfferEditError("cannot derive a margin from a zero cost unit price")
    if discount >= _ONE:
        if unit_price == 0:
            return _ZERO
        raise OfferEditError("cannot derive a margin from a 100 % discount")

    list_price = q4(unit_price / (_ONE - discount))
    if mode is MarginMode.GROSS:
        if list_price == 0:
            raise OfferEditError("cannot derive a gross margin from a zero unit price")
        candidate = q4(_ONE - (cost / list_price))
    else:
        candidate = q4((list_price / cost) - _ONE)

    # Rounding to four decimals can move the price by a few quantisation steps
    # for costs above 100; check nearby margins and accept deterministic drift
    # within the same tolerance the strict offer-line schema allows.
    best: tuple[Decimal, Decimal] | None = None
    for delta in (
        _ZERO,
        Decimal("-0.0001"),
        Decimal("0.0001"),
        Decimal("-0.0002"),
        Decimal("0.0002"),
        Decimal("-0.0003"),
        Decimal("0.0003"),
        Decimal("-0.0004"),
        Decimal("0.0004"),
        Decimal("-0.0005"),
        Decimal("0.0005"),
    ):
        trial = candidate + delta
        if trial < 0:
            continue
        if mode is MarginMode.GROSS and trial >= _ONE:
            continue
        try:
            expected = _expected_unit_price(cost, trial, mode, discount)
        except PricingError:
            continue
        difference = abs(expected - unit_price)
        if difference == 0:
            return trial
        tolerance = selling_price_tolerance(cost, trial, mode, discount)
        if difference <= tolerance and (best is None or difference < best[1]):
            best = (trial, difference)
    if best is not None:
        return best[0]
    raise OfferEditError(f"cannot derive an exact {mode.value} margin from unit price {unit_price}")


def _derive_margin(
    line: CustomerOfferLine,
    *,
    unit_price: Decimal,
    mode: MarginMode,
    discount: Decimal,
) -> Decimal:
    return _derive_margin_for_cost(
        line.cost_unit_price_net,
        unit_price=unit_price,
        mode=mode,
        discount=discount,
    )


def _edit_line(line: CustomerOfferLine, edit: OfferLineEdit) -> CustomerOfferLine:
    if line.position_number in {_FREIGHT, _PALLET}:
        raise OfferEditError("freight and pallet surcharges are edited through their dedicated fields")

    quantity = edit.quantity if edit.quantity is not None else line.quantity
    if quantity <= 0:
        raise OfferEditError("quantity must be greater than zero")
    vat_rate = edit.vat_rate if edit.vat_rate is not None else line.vat_rate
    mode = edit.margin_mode if edit.margin_mode is not None else line.margin_mode
    discount = edit.discount_rate if edit.discount_rate is not None else line.discount_rate
    margin = edit.margin_rate if edit.margin_rate is not None else None

    try:
        if edit.unit_price_net is not None:
            unit_price = q4(edit.unit_price_net)
            if margin is not None:
                expected = _expected_unit_price(line.cost_unit_price_net, margin, mode, discount)
                tolerance = selling_price_tolerance(line.cost_unit_price_net, margin, mode, discount)
                if abs(expected - unit_price) > tolerance:
                    formula = _formula_label(mode, discount)
                    raise OfferEditError(f"unit price {unit_price} does not equal {formula} = {expected}")
            else:
                margin = _derive_margin(
                    line,
                    unit_price=unit_price,
                    mode=mode,
                    discount=discount,
                )
        else:
            margin = margin if margin is not None else line.margin_rate
            unit_price = _expected_unit_price(line.cost_unit_price_net, margin, mode, discount)
    except PricingError as exc:
        raise OfferEditError(str(exc)) from exc

    return line.model_copy(
        update={
            "quantity": quantity,
            "vat_rate": vat_rate,
            "margin_rate": margin,
            "margin_mode": mode,
            "discount_rate": discount,
            "unit_price_net": unit_price,
            "total_net": q2(quantity * unit_price),
        }
    )


def _new_line(offer: CustomerOffer, create: OfferLineCreate) -> CustomerOfferLine:
    position = create.position_number.strip()
    if not position:
        raise OfferEditError("new offer lines need a position_number")
    if position in {_FREIGHT, _PALLET}:
        raise OfferEditError("FREIGHT and PALLET positions are reserved for surcharges")
    quantity = create.quantity
    if quantity <= 0:
        raise OfferEditError("quantity must be greater than zero")
    if create.cost_unit_price_net < 0:
        raise OfferEditError("cost_unit_price_net must not be negative")
    vat_rate = create.vat_rate if create.vat_rate is not None else offer.vat_rate
    mode = create.margin_mode
    discount = create.discount_rate
    margin = create.margin_rate if create.margin_rate is not None else offer.margin_rate
    try:
        if create.unit_price_net is not None:
            unit_price = q4(create.unit_price_net)
            if create.margin_rate is not None:
                expected = _expected_unit_price(create.cost_unit_price_net, margin, mode, discount)
                tolerance = selling_price_tolerance(create.cost_unit_price_net, margin, mode, discount)
                if abs(expected - unit_price) > tolerance:
                    formula = _formula_label(mode, discount)
                    raise OfferEditError(f"unit price {unit_price} does not equal {formula} = {expected}")
            else:
                margin = _derive_margin_for_cost(
                    create.cost_unit_price_net,
                    unit_price=unit_price,
                    mode=mode,
                    discount=discount,
                )
        else:
            unit_price = _expected_unit_price(create.cost_unit_price_net, margin, mode, discount)
    except PricingError as exc:
        raise OfferEditError(str(exc)) from exc
    return CustomerOfferLine(
        position_number=position,
        description=create.description,
        tender_item_id=create.tender_item_id,
        supplier_quote_line_id=create.supplier_quote_line_id,
        quantity=quantity,
        unit=create.unit,
        cost_unit_price_net=create.cost_unit_price_net,
        margin_rate=margin,
        margin_mode=mode,
        discount_rate=discount,
        unit_price_net=unit_price,
        total_net=q2(quantity * unit_price),
        vat_rate=vat_rate,
    )


def edit_draft_offer(
    offer: CustomerOffer,
    *,
    customer_name: str | None = None,
    customer_contact_email: str | None | object = _UNSET,
    valid_until: date | None = None,
    freight_flat_net: Decimal | None = None,
    pallet_unit_net: Decimal | None = None,
    pallet_count: int | None = None,
    lines: Sequence[OfferLineEdit] = (),
    add_lines: Sequence[OfferLineCreate] = (),
    remove_line_ids: Sequence[UUID] = (),
    remove_positions: Sequence[str] = (),
) -> CustomerOffer:
    """Apply edits to a DRAFT offer and recalculate all deterministic totals."""

    if offer.status is not CustomerOfferStatus.DRAFT:
        raise OfferEditError(f"only DRAFT offers can be edited; this offer is {offer.status.value}")

    updated_lines = [line.model_copy() for line in offer.lines]
    removed_ids = set(remove_line_ids)
    removed_positions = {position.strip() for position in remove_positions if position.strip()}
    for removed_position in removed_positions:
        if removed_position in {_FREIGHT, _PALLET}:
            raise OfferEditError("freight and pallet surcharges are edited through their dedicated fields")
    known_ids = {line.id for line in updated_lines}
    known_positions = {line.position_number for line in updated_lines}
    unknown_ids = sorted(str(line_id) for line_id in removed_ids - known_ids)
    if unknown_ids:
        raise OfferEditError("offer line(s) do not exist: " + ", ".join(unknown_ids))
    unknown_positions = sorted(removed_positions - known_positions)
    if unknown_positions:
        raise OfferEditError("offer line(s) do not exist: " + ", ".join(unknown_positions))
    removed_line_ids = {
        line.id
        for line in updated_lines
        if line.id in removed_ids or line.position_number in removed_positions
    }
    if removed_line_ids:
        updated_lines = [line for line in updated_lines if line.id not in removed_line_ids]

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

    if add_lines:
        existing_positions = {line.position_number for line in updated_lines}
        for create in add_lines:
            line = _new_line(offer, create)
            if line.position_number in existing_positions:
                raise OfferEditError(f"offer line position {line.position_number!r} already exists")
            existing_positions.add(line.position_number)
            updated_lines.append(line)

    current_freight, current_pallet_unit, current_pallet_count = _charge_values(updated_lines)
    freight = current_freight if freight_flat_net is None else q2(freight_flat_net)
    pallet_unit = current_pallet_unit if pallet_unit_net is None else q2(pallet_unit_net)
    pallets = current_pallet_count if pallet_count is None else pallet_count
    if freight < 0 or pallet_unit < 0 or pallets < 0:
        raise OfferEditError("freight and pallet values must not be negative")

    has_charge_lines = any(line.position_number in {_FREIGHT, _PALLET} for line in updated_lines)
    if (
        freight_flat_net is not None
        or pallet_unit_net is not None
        or pallet_count is not None
        or has_charge_lines
    ):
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
                    cost_unit_price_net=q2(charge.unit_price_net),
                    margin_rate=Decimal("0.0000"),
                    margin_mode=MarginMode.MARKUP,
                    discount_rate=_ZERO,
                    unit_price_net=q2(charge.unit_price_net),
                    total_net=q2(charge.total_net),
                    vat_rate=offer.vat_rate,
                )
            )

    if not updated_lines:
        raise OfferEditError("an offer needs at least one line")

    total_net = q2(sum((line.total_net for line in updated_lines), start=Decimal("0.00")))
    by_rate: dict[Decimal, Decimal] = {}
    for line in updated_lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=Decimal("0.00")))
    total_gross = q2(total_net + total_vat)

    data = offer.model_dump()
    if customer_contact_email is _UNSET:
        contact_email = offer.customer_contact_email
    elif customer_contact_email is None or str(customer_contact_email).strip() == "":
        contact_email = None
    else:
        contact_email = str(customer_contact_email).strip()
    data.update(
        {
            "customer_name": (customer_name or offer.customer_name).strip(),
            "customer_contact_email": contact_email,
            "valid_until": valid_until or offer.valid_until,
            "lines": [line.model_dump() for line in updated_lines],
            "total_net": total_net,
            "total_vat": total_vat,
            "total_gross": total_gross,
            "updated_at": datetime.now(UTC),
        }
    )
    return CustomerOffer.model_validate(data)
