"""Deterministic pricing engine for Project Yasmina.

Everything here is pure ``Decimal`` arithmetic: no floats, no LLM calls, no I/O.
The service applies supplier volume tiers, optional MOQ/pack rounding, margin
(cost-plus markup or gross margin), discounts and German VAT, and returns
cent-rounded totals.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from src.models.enums import MarginMode, UnitOfMeasure
from src.models.schemas import SupplierQuoteLine, q2, q4

__all__ = [
    "ChargePricing",
    "OfferPricing",
    "PricedCharge",
    "PricedLine",
    "PricingError",
    "PricingService",
    "apply_discount_rate",
    "calculate_unit_price",
    "combine_discount_rates",
    "round_quantity",
    "select_tier_price",
]

_ZERO = Decimal("0.00")
_ONE = Decimal("1")


class PricingError(ValueError):
    """Raised when pricing input is invalid or non-deterministic."""


@dataclass(frozen=True, slots=True)
class PricedLine:
    """One priced line, including the tier/MOQ decisions that produced it."""

    requested_quantity: Decimal
    billed_quantity: Decimal
    unit: UnitOfMeasure
    cost_unit_price_net: Decimal
    margin_rate: Decimal
    unit_price_net: Decimal
    total_net: Decimal
    applied_tier_quantity: Decimal | None = None
    moq: Decimal | None = None
    pack_size: int | None = None
    margin_mode: MarginMode = MarginMode.MARKUP
    discount_rate: Decimal = Decimal("0.0000")


@dataclass(frozen=True, slots=True)
class PricedCharge:
    """A freight or pallet surcharge represented as a zero-margin line."""

    kind: Literal["freight", "pallet"]
    description: str
    quantity: Decimal
    unit: UnitOfMeasure
    unit_price_net: Decimal
    total_net: Decimal


@dataclass(frozen=True, slots=True)
class ChargePricing:
    """Deterministic freight and pallet surcharges for one offer."""

    charges: tuple[PricedCharge, ...]
    freight_net: Decimal
    pallet_net: Decimal
    pallet_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal


@dataclass(frozen=True, slots=True)
class OfferPricing:
    """Totals for a set of priced lines, including freight and pallets."""

    lines: tuple[PricedLine, ...]
    total_net: Decimal
    vat_rate: Decimal
    total_vat: Decimal
    total_gross: Decimal
    freight_net: Decimal = _ZERO
    pallet_net: Decimal = _ZERO
    pallet_count: int = 0
    charges: tuple[PricedCharge, ...] = ()


def _decimal(value: Decimal | int, name: str) -> Decimal:
    if isinstance(value, bool):
        raise PricingError(f"{name} must be a Decimal, not bool")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    raise PricingError(f"{name} must be a Decimal or int, not {type(value).__name__}")


def _margin_mode(value: MarginMode | str) -> MarginMode:
    if isinstance(value, MarginMode):
        return value
    try:
        return MarginMode(str(value).strip().lower())
    except ValueError as exc:
        raise PricingError("margin_mode must be 'markup' or 'gross'") from exc


def _discount(value: Decimal | int, name: str = "discount_rate") -> Decimal:
    discount = _decimal(value, name)
    if discount < 0 or discount > 1:
        raise PricingError(f"{name} must be between 0 and 1")
    return discount


def _ceil_multiple(quantity: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise PricingError("rounding step must be positive")
    return (quantity / step).to_integral_value(rounding=ROUND_CEILING) * step


def round_quantity(
    quantity: Decimal | int,
    *,
    moq: Decimal | int | None = None,
    pack_size: int | None = None,
) -> Decimal:
    """Round a quantity up to MOQ and/or full-pack multiples.

    MOQ is applied first, then the pack size. Passing neither leaves the
    quantity unchanged.
    """

    result = _decimal(quantity, "quantity")
    if result <= 0:
        raise PricingError("quantity must be positive")

    if moq is not None:
        moq_value = _decimal(moq, "moq")
        if moq_value <= 0:
            raise PricingError("moq must be positive")
        result = _ceil_multiple(result, moq_value)

    if pack_size is not None:
        if pack_size <= 0:
            raise PricingError("pack_size must be positive")
        result = _ceil_multiple(result, Decimal(pack_size))

    return result


def select_tier_price(
    line: SupplierQuoteLine,
    quantity: Decimal,
) -> tuple[Decimal, Decimal | None]:
    """Return ``(unit_price, applied_min_quantity)`` for a quantity.

    The highest qualifying volume tier wins; below the first tier the base
    price applies. Tiers are validated as strictly increasing by the schema.
    """

    if quantity <= 0:
        raise PricingError("quantity must be positive")

    applied: Decimal | None = None
    price = _decimal(line.unit_price_net, "unit_price_net")
    for tier in sorted(line.tiers, key=lambda item: item.min_quantity):
        if quantity >= tier.min_quantity:
            price = _decimal(tier.unit_price_net, "tier unit_price_net")
            applied = tier.min_quantity
    return price, applied


def calculate_unit_price(
    cost_unit_price_net: Decimal,
    margin_rate: Decimal,
    *,
    margin_mode: MarginMode | str = MarginMode.MARKUP,
) -> Decimal:
    """Calculate a customer list unit price from cost, rounded to 4 dp.

    ``markup`` keeps the historic cost-plus formula ``cost * (1 + margin)``.
    ``gross`` computes ``cost / (1 - margin)`` and requires ``margin < 1``.
    """

    cost = _decimal(cost_unit_price_net, "cost_unit_price_net")
    margin = _decimal(margin_rate, "margin_rate")
    mode = _margin_mode(margin_mode)
    if cost < 0:
        raise PricingError("cost_unit_price_net must not be negative")
    if margin < 0 or margin > 5:
        raise PricingError("margin_rate must be between 0 and 5")
    if mode is MarginMode.GROSS:
        if margin >= 1:
            raise PricingError("gross margin_rate must be less than 1")
        return q4(cost / (_ONE - margin))

    return q4(cost * (_ONE + margin))


def apply_discount_rate(
    unit_price_net: Decimal,
    discount_rate: Decimal | int = Decimal("0.0000"),
) -> Decimal:
    """Apply a 0..1 discount to a list unit price, rounded to 4 dp."""

    price = _decimal(unit_price_net, "unit_price_net")
    if price < 0:
        raise PricingError("unit_price_net must not be negative")
    discount = _discount(discount_rate)
    return q4(price * (_ONE - discount))


def combine_discount_rates(*discount_rates: Decimal | int) -> Decimal:
    """Combine multiplicative discount rates into one 0..1 discount rate."""

    remaining = _ONE
    for rate in discount_rates:
        discount = _discount(rate)
        remaining *= _ONE - discount
    return q4(_ONE - remaining)


class PricingService:
    """Apply tiers, MOQ/pack rounding, margin, discounts and VAT deterministically."""

    def __init__(
        self,
        *,
        default_vat_rate: Decimal = Decimal("0.19"),
        default_margin_rate: Decimal = Decimal("0.15"),
    ) -> None:
        vat = _decimal(default_vat_rate, "default_vat_rate")
        margin = _decimal(default_margin_rate, "default_margin_rate")
        if vat < 0 or vat > 1:
            raise PricingError("default_vat_rate must be between 0 and 1")
        if margin < 0 or margin > 5:
            raise PricingError("default_margin_rate must be between 0 and 5")
        self.default_vat_rate = vat
        self.default_margin_rate = margin

    def price_line(
        self,
        line: SupplierQuoteLine,
        *,
        quantity: Decimal | int | None = None,
        margin_rate: Decimal | int | None = None,
        round_to_moq: bool = False,
        margin_mode: MarginMode | str = MarginMode.MARKUP,
        discount_rate: Decimal | int = Decimal("0.0000"),
    ) -> PricedLine:
        requested = _decimal(quantity if quantity is not None else line.quantity, "quantity")
        if requested <= 0:
            raise PricingError("quantity must be positive")

        margin = _decimal(
            margin_rate if margin_rate is not None else self.default_margin_rate,
            "margin_rate",
        )
        mode = _margin_mode(margin_mode)
        discount = _discount(_decimal(discount_rate, "discount_rate"))
        moq = _decimal(line.moq, "moq") if line.moq is not None else None
        if round_to_moq and line.pack_size is not None:
            rounding_pack = line.pack_size if line.unit is UnitOfMeasure.STUECK else 1
            billed = round_quantity(requested, moq=moq, pack_size=rounding_pack)
        else:
            billed = round_quantity(requested, moq=moq) if round_to_moq else requested
        cost, applied_tier = select_tier_price(line, billed)
        list_price = calculate_unit_price(cost, margin, margin_mode=mode)
        unit_price = apply_discount_rate(list_price, discount)
        total = q2(billed * unit_price)

        return PricedLine(
            requested_quantity=requested,
            billed_quantity=billed,
            unit=line.unit,
            cost_unit_price_net=cost,
            margin_rate=margin,
            unit_price_net=unit_price,
            total_net=total,
            applied_tier_quantity=applied_tier,
            moq=moq,
            pack_size=line.pack_size,
            margin_mode=mode,
            discount_rate=discount,
        )

    def calculate_charges(
        self,
        *,
        freight_flat_net: Decimal | int = _ZERO,
        pallet_unit_net: Decimal | int = _ZERO,
        pallet_count: int = 0,
        vat_rate: Decimal | int | None = None,
    ) -> ChargePricing:
        """Calculate flat freight and per-pallet fees with the offer VAT rate.

        Both surcharges are represented as zero-margin lines by the workflow,
        so their net amounts participate in the normal line/VAT reconciliation.
        """

        freight_raw = _decimal(freight_flat_net, "freight_flat_net")
        pallet_raw = _decimal(pallet_unit_net, "pallet_unit_net")
        if freight_raw < 0:
            raise PricingError("freight_flat_net must not be negative")
        if pallet_raw < 0:
            raise PricingError("pallet_unit_net must not be negative")
        freight = q2(freight_raw)
        pallet_rate = q2(pallet_raw)
        if isinstance(pallet_count, bool) or not isinstance(pallet_count, int):
            raise PricingError("pallet_count must be an int")
        if pallet_count < 0:
            raise PricingError("pallet_count must not be negative")

        charges: list[PricedCharge] = []
        if freight > 0:
            charges.append(
                PricedCharge(
                    kind="freight",
                    description="Freight (flat)",
                    quantity=_ONE,
                    unit=UnitOfMeasure.STUECK,
                    unit_price_net=freight,
                    total_net=freight,
                )
            )

        pallet_net = _ZERO
        if pallet_count > 0 and pallet_rate > 0:
            pallet_net = q2(pallet_rate * pallet_count)
            charges.append(
                PricedCharge(
                    kind="pallet",
                    description=f"Pallet fee ({pallet_count} pallet(s))",
                    quantity=Decimal(pallet_count),
                    unit=UnitOfMeasure.PALETTE,
                    unit_price_net=pallet_rate,
                    total_net=pallet_net,
                )
            )

        vat = _decimal(
            vat_rate if vat_rate is not None else self.default_vat_rate,
            "vat_rate",
        )
        if vat < 0 or vat > 1:
            raise PricingError("vat_rate must be between 0 and 1")
        total_net = q2(freight + pallet_net)
        total_vat = q2(total_net * vat)
        return ChargePricing(
            charges=tuple(charges),
            freight_net=freight,
            pallet_net=pallet_net,
            pallet_count=pallet_count,
            total_net=total_net,
            total_vat=total_vat,
            total_gross=q2(total_net + total_vat),
        )

    def price_offer(
        self,
        lines: Sequence[SupplierQuoteLine],
        *,
        margin_rate: Decimal | int | None = None,
        vat_rate: Decimal | int | None = None,
        margin_rates: Sequence[Decimal | int] | None = None,
        vat_rates: Sequence[Decimal | int] | None = None,
        quantities: Sequence[Decimal | int] | None = None,
        round_to_moq: bool = False,
        freight_flat_net: Decimal | int = _ZERO,
        pallet_unit_net: Decimal | int = _ZERO,
        pallet_count: int = 0,
        margin_mode: MarginMode | str = MarginMode.MARKUP,
        margin_modes: Sequence[MarginMode | str] | None = None,
        discount_rate: Decimal | int = Decimal("0.0000"),
        discounts: Sequence[Decimal | int] | None = None,
    ) -> OfferPricing:
        """Price supplier lines plus optional freight/pallet surcharges.

        ``margin_rates``/``vat_rates``/``discounts`` provide optional per-line
        overrides; the global values remain the defaults. The offer-level
        ``discount_rate`` applies multiplicatively to every item line before
        VAT; freight and pallet surcharges are never discounted.
        """

        if not lines:
            raise PricingError("at least one supplier quote line is required")
        for name, values in (
            ("quantities", quantities),
            ("margin_rates", margin_rates),
            ("vat_rates", vat_rates),
            ("discounts", discounts),
            ("margin_modes", margin_modes),
        ):
            if values is not None and len(values) != len(lines):
                raise PricingError(f"{name} length must match lines length")

        vat = _decimal(vat_rate if vat_rate is not None else self.default_vat_rate, "vat_rate")
        if vat < 0 or vat > 1:
            raise PricingError("vat_rate must be between 0 and 1")

        margin = _decimal(
            margin_rate if margin_rate is not None else self.default_margin_rate,
            "margin_rate",
        )
        offer_discount = _discount(_decimal(discount_rate, "discount_rate"))
        priced: list[PricedLine] = []
        line_vat_rates: list[Decimal] = []
        for index, line in enumerate(lines):
            quantity = quantities[index] if quantities is not None else None
            line_margin = margin_rates[index] if margin_rates is not None else margin
            line_vat = _decimal(vat_rates[index], "vat_rate") if vat_rates is not None else vat
            if line_vat < 0 or line_vat > 1:
                raise PricingError("vat_rate must be between 0 and 1")
            line_mode = margin_modes[index] if margin_modes is not None else margin_mode
            line_discount = _discount(
                _decimal(discounts[index], "discount_rate") if discounts is not None else Decimal("0"),
                "discount_rate",
            )
            combined_discount = combine_discount_rates(line_discount, offer_discount)
            line_vat_rates.append(line_vat)
            priced.append(
                self.price_line(
                    line,
                    quantity=quantity,
                    margin_rate=line_margin,
                    round_to_moq=round_to_moq,
                    margin_mode=line_mode,
                    discount_rate=combined_discount,
                )
            )

        charges = self.calculate_charges(
            freight_flat_net=freight_flat_net,
            pallet_unit_net=pallet_unit_net,
            pallet_count=pallet_count,
            vat_rate=vat,
        )
        net = q2(sum((line.total_net for line in priced), start=_ZERO) + charges.total_net)
        by_rate: dict[Decimal, Decimal] = {}
        for priced_line, line_vat in zip(priced, line_vat_rates, strict=True):
            by_rate[line_vat] = by_rate.get(line_vat, _ZERO) + priced_line.total_net
        if charges.total_net > 0:
            by_rate[vat] = by_rate.get(vat, _ZERO) + charges.total_net
        total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=_ZERO))
        total_gross = q2(net + total_vat)
        return OfferPricing(
            lines=tuple(priced),
            total_net=net,
            vat_rate=vat,
            total_vat=total_vat,
            total_gross=total_gross,
            freight_net=charges.freight_net,
            pallet_net=charges.pallet_net,
            pallet_count=charges.pallet_count,
            charges=charges.charges,
        )
