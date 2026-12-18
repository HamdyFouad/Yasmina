"""LangGraph nodes for tender enrichment, matching, pricing and approval."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from uuid import UUID

from pydantic import ValidationError

from src.agents.state import AgentContext, AgentState, AgentStatus
from src.models.enums import (
    CustomerOfferStatus,
    MarginMode,
    StandardizedColor,
    UnitOfMeasure,
)
from src.models.schemas import (
    CustomerOffer,
    CustomerOfferLine,
    SupplierQuoteLine,
    Tender,
    TenderItem,
    q2,
    q4,
)
from src.parsers.gaeb_parser import write_x84
from src.parsers.normalizers import (
    normalize_color,
    normalize_glove_size,
    normalize_material,
)
from src.services.pricing_service import (
    combine_discount_rates,
    round_quantity,
    select_tier_price,
)
from src.services.unit_converter import UnitConversionError

__all__ = [
    "approval_gate",
    "enrich_specs",
    "export_offer",
    "match_catalog",
    "price_offer",
    "route_after_approval",
    "route_after_price",
    "route_after_triage",
    "triage_tender",
]

_THICKNESS_RE = re.compile(r"(?P<value>\d+(?:[.,]\d+)?)\s*(?P<unit>µm|um|mikron|micron|mm)?", re.IGNORECASE)
_PACK_RE = re.compile(r"(\d+(?:[.,]\d{3})*)")


def _append(state: AgentState, key: str, value: str) -> list[str]:
    return [*cast(list[str], state.get(key, [])), value]


def _spec_attr(raw: Any, name: str) -> str | None:
    value = getattr(raw, name, None)
    return str(value).strip() if value is not None and str(value).strip() else None


def _thickness(value: str | None) -> Decimal | None:
    """Extract a thickness and normalize it to millimetres."""

    if not value:
        return None
    match = _THICKNESS_RE.search(value)
    if match is None:
        return None
    try:
        number = Decimal(match.group("value").replace(",", "."))
    except InvalidOperation:
        return None
    unit = (match.group("unit") or "µm").lower()
    millimetres = number if unit == "mm" else number / Decimal(1000)
    if millimetres < Decimal("0.001") or millimetres > Decimal("2.000"):
        return None
    return millimetres.quantize(Decimal("0.001"))


def _pack_size(value: str | None) -> int | None:
    if not value:
        return None
    match = _PACK_RE.search(value)
    if match is None:
        return None
    try:
        number = Decimal(match.group(1).replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None
    if number <= 0 or number != number.to_integral_value():
        return None
    return int(number)


def _enrich_item(item: TenderItem, raw: Any) -> TenderItem:
    updates: dict[str, Any] = {}

    if item.material is None:
        material = normalize_material(_spec_attr(raw, "material") or "")
        if material.value != "NOT_APPLICABLE":
            updates["material"] = material
    if item.color is None:
        color = normalize_color(_spec_attr(raw, "color") or "")
        if color is not StandardizedColor.UNKNOWN:
            updates["color"] = color
    if item.glove_size.value == "NOT_APPLICABLE":
        glove_size = normalize_glove_size(_spec_attr(raw, "glove_size") or "")
        if glove_size.value != "NOT_APPLICABLE":
            updates["glove_size"] = glove_size
    if item.thickness_mm is None:
        thickness = _thickness(_spec_attr(raw, "thickness"))
        if thickness is not None:
            updates["thickness_mm"] = thickness
    if item.pack_size is None:
        pack_size = _pack_size(_spec_attr(raw, "pack_size"))
        if pack_size is not None:
            updates["pack_size"] = pack_size

    return item.model_copy(update=updates) if updates else item


def _triage_text(tender: Tender) -> str:
    item_text = " ".join(
        f"{item.position_number} {item.short_text} {item.long_text or ''}".strip() for item in tender.items
    )
    return (
        f"Title: {tender.title}\n"
        f"Client: {tender.client_name}\n"
        f"Description: {tender.description or ''}\n"
        f"CPV: {', '.join(tender.cpv_codes) or 'none'}\n"
        f"Positions: {item_text}"
    )[:12000]


def triage_tender(state: AgentState, context: AgentContext) -> dict[str, Any]:
    """Optional live-LLM relevance classification before enrichment/pricing."""

    tender = state.get("tender")
    if tender is None or context.llm is None:
        return {}
    method = getattr(context.llm, "triage_tender", None)
    if not callable(method):
        return {}

    try:
        result = method(_triage_text(tender), cpv_codes=list(tender.cpv_codes))
        data = result.model_dump() if hasattr(result, "model_dump") else dict(result)
    except Exception as exc:
        return {
            "warnings": _append(
                state,
                "warnings",
                f"LLM triage failed; continuing deterministically: {exc}",
            )
        }

    if not bool(data.get("is_relevant", True)):
        return {
            "status": AgentStatus.TRIAGE_REJECTED,
            "triage": data,
            "errors": _append(
                state,
                "errors",
                f"tender triaged as not relevant: {data.get('reason', 'no reason supplied')}",
            ),
        }
    return {"triage": data}


def enrich_specs(state: AgentState, context: AgentContext) -> dict[str, Any]:
    """Optional LLM extraction of missing material/colour/size/pack hints."""

    tender = state.get("tender")
    if tender is None:
        return {"status": AgentStatus.FAILED, "errors": ["no tender in agent state"]}
    if context.llm is None:
        return {}

    warnings = list(state.get("warnings", []))
    items: list[TenderItem] = []
    changed = False
    for item in tender.items:
        needs_enrichment = (
            item.material is None
            or item.color is None
            or item.glove_size.value == "NOT_APPLICABLE"
            or item.thickness_mm is None
            or item.pack_size is None
        )
        if not needs_enrichment:
            items.append(item)
            continue
        try:
            raw = context.llm.extract_item_specs(f"{item.short_text} {item.long_text or ''}".strip())
            enriched = _enrich_item(item, raw)
        except Exception as exc:  # LLM/network failures must not abort deterministic pricing
            warnings.append(f"LLM enrichment failed for position {item.position_number}: {exc}")
            items.append(item)
            continue
        if enriched != item:
            changed = True
        items.append(enriched)

    if not changed:
        return {"warnings": warnings}
    try:
        enriched_tender = Tender.model_validate(tender.model_copy(update={"items": items}).model_dump())
    except ValidationError as exc:
        warnings.append(f"enriched tender failed validation, keeping original: {exc}")
        return {"warnings": warnings}
    return {"tender": enriched_tender, "warnings": warnings}


def match_catalog(state: AgentState, context: AgentContext) -> dict[str, Any]:
    """Populate review candidates for every tender position (no mutations)."""

    tender = state.get("tender")
    catalog = state.get("catalog", [])
    if tender is None:
        return {"status": AgentStatus.FAILED, "errors": ["no tender in agent state"]}
    if not catalog:
        return {}

    matches = {}
    for item in tender.items:
        results = context.matcher.rank(item, catalog, limit=5)
        if results:
            matches[item.position_number] = results
    return {"matches": matches}


def _best_quote_line(
    quotes: list[SupplierQuoteLine],
    item: TenderItem,
    *,
    quantity: Decimal | None = None,
    round_to_moq: bool = False,
) -> SupplierQuoteLine | None:
    eligible = [line for line in quotes if line.unit is item.unit]
    if not eligible:
        return None
    effective_quantity = quantity if quantity is not None else item.quantity

    def sort_key(line: SupplierQuoteLine) -> tuple[Decimal, Decimal, int]:
        billed = effective_quantity
        if round_to_moq:
            moq = line.moq
            if line.pack_size is not None:
                rounding_pack = line.pack_size if line.unit is UnitOfMeasure.STUECK else 1
                billed = round_quantity(effective_quantity, moq=moq, pack_size=rounding_pack)
            else:
                billed = round_quantity(effective_quantity, moq=moq)
        tier_price, _ = select_tier_price(line, billed)
        if round_to_moq:
            return billed * tier_price, tier_price, line.line_number
        return tier_price, Decimal("0"), line.line_number

    return min(eligible, key=sort_key)


def price_offer(state: AgentState, context: AgentContext) -> dict[str, Any]:
    """Price all tender positions and build an unsigned draft offer."""

    tender = state.get("tender")
    request = state.get("offer_request")
    quotes = state.get("supplier_quotes", [])
    if tender is None or request is None:
        return {"status": AgentStatus.FAILED, "errors": ["tender and offer_request are required"]}

    errors = list(state.get("errors", []))
    warnings = list(state.get("warnings", []))

    existing = state.get("offer")
    if existing is not None and existing.status in {
        CustomerOfferStatus.APPROVED,
        CustomerOfferStatus.SENT,
        CustomerOfferStatus.ACCEPTED,
    }:
        return {}

    lines_by_item: dict[UUID, list[SupplierQuoteLine]] = {}
    for quote in quotes:
        for line in quote.lines:
            if line.tender_item_id is not None:
                lines_by_item.setdefault(line.tender_item_id, []).append(line)

    overrides_by_item = {
        override.tender_item_id: override
        for override in request.line_overrides
        if override.tender_item_id is not None
    }
    overrides_by_position = {
        (override.position_number or "").strip().casefold(): override
        for override in request.line_overrides
        if override.position_number
    }

    position_totals: dict[str, int] = {}
    for tender_item in tender.items:
        position_totals[tender_item.position_number] = position_totals.get(tender_item.position_number, 0) + 1
    used_positions: set[str] = set()

    offer_lines: list[CustomerOfferLine] = []
    pricing_previews: list[dict[str, Any]] = []
    for item in tender.items:
        raw_position = item.position_number
        line_position = raw_position
        if position_totals.get(raw_position, 0) > 1:
            suffix = (item.lot or str(item.id)).strip()
            base_position = f"{raw_position} [{suffix}]"
            line_position = base_position[:64]
            counter = 2
            while line_position in used_positions:
                extra = f" #{counter}"
                line_position = f"{base_position[: 64 - len(extra)]}{extra}"
                counter += 1
        used_positions.add(line_position)
        candidates = lines_by_item.get(item.id, [])
        if not candidates:
            errors.append(f"no supplier quote line linked to position {item.position_number}")
            continue
        eligible: list[SupplierQuoteLine] = []
        conversion_errors: list[str] = []
        for candidate in candidates:
            try:
                eligible.append(context.converter.convert_line(candidate, item.unit))
            except UnitConversionError as exc:
                conversion_errors.append(str(exc))
        if not eligible:
            detail = "; ".join(conversion_errors) if conversion_errors else "no matching unit"
            errors.append(f"unit conversion required for position {item.position_number}: {detail}")
            continue
        override = overrides_by_item.get(item.id) or overrides_by_position.get(
            item.position_number.strip().casefold()
        )
        line_margin = (
            override.margin_rate if override and override.margin_rate is not None else request.margin_rate
        )
        line_vat = override.vat_rate if override and override.vat_rate is not None else request.vat_rate
        line_quantity = override.quantity if override and override.quantity is not None else item.quantity
        line_mode = (
            override.margin_mode if override and override.margin_mode is not None else request.margin_mode
        )
        line_discount = (
            override.discount_rate if override and override.discount_rate is not None else Decimal("0.0000")
        )
        combined_discount = combine_discount_rates(line_discount, request.discount_rate)
        best_line = _best_quote_line(
            eligible,
            item,
            quantity=line_quantity,
            round_to_moq=request.round_to_moq,
        )
        if best_line is None:
            errors.append(f"no usable quote line for position {item.position_number}")
            continue

        priced = context.pricing.price_line(
            best_line,
            quantity=line_quantity,
            margin_rate=line_margin,
            round_to_moq=request.round_to_moq,
            margin_mode=line_mode,
            discount_rate=combined_discount,
        )
        offer_lines.append(
            CustomerOfferLine(
                position_number=line_position,
                description=item.short_text,
                tender_item_id=item.id,
                supplier_quote_line_id=best_line.id,
                quantity=priced.billed_quantity,
                unit=best_line.unit,
                cost_unit_price_net=priced.cost_unit_price_net,
                margin_rate=priced.margin_rate,
                margin_mode=priced.margin_mode,
                discount_rate=priced.discount_rate,
                unit_price_net=priced.unit_price_net,
                total_net=priced.total_net,
                vat_rate=line_vat,
            )
        )
        pricing_previews.append(
            {
                "position_number": line_position,
                "description": item.short_text,
                "tender_item_id": str(item.id),
                "supplier_quote_line_id": str(best_line.id),
                "requested_quantity": str(q4(priced.requested_quantity)),
                "billed_quantity": str(q4(priced.billed_quantity)),
                "applied_tier_quantity": (
                    str(q4(priced.applied_tier_quantity))
                    if priced.applied_tier_quantity is not None
                    else None
                ),
                "cost_unit_price_net": str(q4(priced.cost_unit_price_net)),
                "unit_price_net": str(q4(priced.unit_price_net)),
                "total_net": str(q2(priced.total_net)),
                "moq": str(q4(priced.moq)) if priced.moq is not None else None,
                "pack_size": priced.pack_size,
                "margin_mode": priced.margin_mode.value,
                "discount_rate": str(priced.discount_rate),
            }
        )

    if errors or not offer_lines:
        return {"status": AgentStatus.FAILED, "errors": errors, "warnings": warnings}

    charges = context.pricing.calculate_charges(
        freight_flat_net=request.freight_flat_net,
        pallet_unit_net=request.pallet_unit_net,
        pallet_count=request.pallet_count,
        vat_rate=request.vat_rate,
    )
    for charge in charges.charges:
        offer_lines.append(
            CustomerOfferLine(
                position_number="FREIGHT" if charge.kind == "freight" else "PALLET",
                description=charge.description,
                quantity=charge.quantity,
                unit=charge.unit,
                cost_unit_price_net=charge.unit_price_net,
                margin_rate=Decimal("0.0000"),
                margin_mode=MarginMode.MARKUP,
                discount_rate=Decimal("0.0000"),
                unit_price_net=charge.unit_price_net,
                total_net=charge.total_net,
                vat_rate=request.vat_rate,
            )
        )

    total_net = q2(sum((offer_line.total_net for offer_line in offer_lines), start=Decimal("0.00")))
    by_rate: dict[Decimal, Decimal] = {}
    for offer_line in offer_lines:
        by_rate[offer_line.vat_rate] = (
            by_rate.get(offer_line.vat_rate, Decimal("0.00")) + offer_line.total_net
        )
    total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=Decimal("0.00")))
    total_gross = q2(total_net + total_vat)
    try:
        offer = CustomerOffer(
            offer_number=request.offer_number,
            customer_name=request.customer_name,
            customer_contact_email=request.customer_contact_email,
            customer_reference=tender.tender_number,
            tender_id=tender.id,
            status=CustomerOfferStatus.DRAFT,
            currency=tender.currency,
            lines=offer_lines,
            margin_rate=request.margin_rate,
            total_net=total_net,
            vat_rate=request.vat_rate,
            total_vat=total_vat,
            total_gross=total_gross,
            valid_until=request.valid_until,
        )
    except ValidationError as exc:
        errors.append(f"draft offer failed validation: {exc}")
        return {"status": AgentStatus.FAILED, "errors": errors, "warnings": warnings}

    return {
        "offer": offer,
        "errors": errors,
        "warnings": warnings,
        "pricing_previews": pricing_previews,
    }


def approval_gate(state: AgentState, context: AgentContext) -> dict[str, Any]:
    """Route an offer to export only after cryptographic approval."""

    offer = state.get("offer")
    if offer is None:
        return {"status": AgentStatus.FAILED, "errors": _append(state, "errors", "no offer to approve")}

    if not context.approval.configured:
        return {
            "status": AgentStatus.PENDING_APPROVAL,
            "warnings": _append(state, "warnings", "no Ed25519 public key configured; approval required"),
        }

    if context.approval.verify(offer):
        return {"status": AgentStatus.APPROVED}

    if offer.ed25519_approval_signature is not None:
        return {
            "status": AgentStatus.APPROVAL_INVALID,
            "errors": _append(state, "errors", "offer signature does not verify against the configured key"),
        }

    return {
        "status": AgentStatus.PENDING_APPROVAL,
        "warnings": _append(state, "warnings", "offer is unsigned and awaits human approval"),
    }


def export_offer(state: AgentState, context: AgentContext) -> dict[str, Any]:
    """Export an approved offer as GAEB X84 when a source document/path is present."""

    offer = state.get("offer")
    if offer is None:
        return {"status": AgentStatus.FAILED, "errors": _append(state, "errors", "no offer to export")}
    if not context.approval.verify(offer):
        return {
            "status": AgentStatus.APPROVAL_INVALID,
            "errors": _append(state, "errors", "refusing to export an unverified offer"),
        }

    document = state.get("gaeb_document")
    output = state.get("export_path")
    if document is None or output is None:
        return {
            "status": AgentStatus.APPROVED,
            "warnings": _append(state, "warnings", "offer approved; no GAEB document/output configured"),
        }

    try:
        warnings = write_x84(
            document,
            offer,
            output,
            approval_service=context.approval,
            tender=state.get("tender"),
        )
    except Exception as exc:
        return {
            "status": AgentStatus.FAILED,
            "errors": _append(state, "errors", f"X84 export failed: {exc}"),
        }
    return {
        "status": AgentStatus.EXPORTED,
        "exported_path": str(output),
        "warnings": [*state.get("warnings", []), *warnings],
    }


def route_after_price(state: AgentState) -> str:
    return "approval" if state.get("offer") is not None else "stop"


def route_after_triage(state: AgentState) -> str:
    return "stop" if state.get("status") == AgentStatus.TRIAGE_REJECTED else "enrich"


def route_after_approval(state: AgentState) -> str:
    return "export" if state.get("status") == AgentStatus.APPROVED else "stop"
