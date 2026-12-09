"""Create idempotent draft offers from extracted supplier e-mails."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.models.email_quotes import ExtractedQuoteLine, ExtractedSupplierQuote
from src.models.enums import (
    AuditEventType,
    Currency,
    CustomerOfferStatus,
    EmailDirection,
    UnitOfMeasure,
)
from src.models.orm import CustomerOffer as CustomerOfferORM
from src.models.orm import EmailMessage
from src.models.schemas import (
    CustomerOffer,
    CustomerOfferLine,
    Tender,
    TenderItem,
    q2,
    q4,
)
from src.repositories.offer_repository import OfferRepository, OfferRepositoryConflict
from src.repositories.tender_repository import TenderRepository
from src.services.audit_service import AuditService
from src.services.email_quote_parser import quote_valid_until

__all__ = ["create_draft_offer_from_quote"]

_UNIT_ALIASES: tuple[tuple[UnitOfMeasure, tuple[str, ...]], ...] = (
    (UnitOfMeasure.KARTON, ("karton", "carton", "box")),
    (UnitOfMeasure.PALETTE, ("palette", "pallet")),
    (UnitOfMeasure.PACK, ("pack", "packung", "bundle")),
    (UnitOfMeasure.ROLLE, ("rolle", "roll")),
    (UnitOfMeasure.KILOGRAMM, ("kg", "kilogramm", "kilogram")),
    (UnitOfMeasure.LITER, ("liter", "litre", "l")),
    (UnitOfMeasure.METER, ("meter", "m")),
    (UnitOfMeasure.QUADRATMETER, ("m²", "qm", "quadratmeter")),
    (UnitOfMeasure.STUECK, ("stück", "stueck", "piece", "pcs", "stk")),
)


def _decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    raw = value.strip().replace(" ", "").replace("\u00a0", "")
    if not raw:
        return None
    if "," in raw and "." in raw:
        raw = (
            raw.replace(".", "").replace(",", ".")
            if raw.rfind(",") > raw.rfind(".")
            else raw.replace(",", "")
        )
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return None
    return number if number > 0 else None


def _unit(value: str | None) -> UnitOfMeasure | None:
    if not value:
        return None
    lowered = value.casefold()
    for unit, aliases in _UNIT_ALIASES:
        if any(alias in lowered for alias in aliases):
            return unit
    return None


def _tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9äöüß]+", value.casefold()) if len(token) >= 3}


def _tender_item_for(line: ExtractedQuoteLine, tender: Tender) -> TenderItem | None:
    if line.position_number:
        for item in tender.items:
            if item.position_number.strip().casefold() == line.position_number.strip().casefold():
                return item
    description_tokens = _tokens(line.description)
    if not description_tokens:
        return None
    scored: list[tuple[float, TenderItem]] = []
    for item in tender.items:
        item_tokens = _tokens(f"{item.short_text} {item.long_text or ''}")
        if not item_tokens:
            continue
        overlap = len(description_tokens & item_tokens) / len(description_tokens)
        if overlap >= 0.55:
            scored.append((overlap, item))
    if not scored:
        return None
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def _offer_lines(
    quote: ExtractedSupplierQuote,
    tender: Tender,
) -> tuple[list[CustomerOfferLine], int]:
    lines: list[CustomerOfferLine] = []
    defaulted_quantities = 0
    for index, line in enumerate(quote.line_items, start=1):
        tender_item = _tender_item_for(line, tender)
        quantity = _decimal(line.quantity) or (tender_item.quantity if tender_item is not None else None)
        if quantity is None:
            quantity = Decimal("1")
            defaulted_quantities += 1
        unit = (
            _unit(line.unit)
            or (tender_item.unit if tender_item is not None else None)
            or UnitOfMeasure.NOT_APPLICABLE
        )
        price = _decimal(line.unit_price_net)
        if price is None and line.total_net:
            total = _decimal(line.total_net)
            if total is not None and quantity is not None:
                price = total / quantity
        if price is None:
            continue
        position = (line.position_number or str(index)).strip() or str(index)
        if any(existing.position_number == position for existing in lines):
            position = f"{index}"
        unit_price = q4(price)
        total_net = q2(quantity * unit_price)
        lines.append(
            CustomerOfferLine(
                position_number=position[:64],
                description=(line.description or f"Position {index}")[:512],
                tender_item_id=tender_item.id if tender_item is not None else None,
                quantity=quantity,
                unit=unit,
                cost_unit_price_net=unit_price,
                margin_rate=Decimal("0"),
                unit_price_net=unit_price,
                total_net=total_net,
                vat_rate=tender.vat_rate,
            )
        )
    if lines:
        return lines, defaulted_quantities
    total = _decimal(quote.total_amount_net)
    if total is None:
        return [], 0
    return [
        CustomerOfferLine(
            position_number="1",
            description=f"Supplier quotation total – {tender.tender_number}"[:512],
            quantity=Decimal("1"),
            unit=UnitOfMeasure.NOT_APPLICABLE,
            cost_unit_price_net=q4(total),
            margin_rate=Decimal("0"),
            unit_price_net=q4(total),
            total_net=q2(total),
            vat_rate=tender.vat_rate,
        )
    ], 0


def _notes(
    *,
    message: EmailMessage,
    quote: ExtractedSupplierQuote,
    defaulted_quantities: int,
    supersedes: str | None = None,
) -> str:
    supplier = message.from_name or message.from_email
    evidence = "\n".join(f"- {item}" for item in quote.source_evidence[:8])
    pdf_sources = list(
        dict.fromkeys(line.source for line in quote.line_items if line.source.startswith("PDF attachment:"))
    )
    parts = [
        "Automatically created from a synced supplier e-mail.",
        f"Email message ID: {message.id}",
    ]
    if message.provider_thread_id:
        parts.append(f"Mail thread ID: {message.provider_thread_id}")
    parts.extend(
        [
            f"Supplier: {supplier} <{message.from_email}>",
            f"Subject: {message.subject}",
        ]
    )
    if supersedes is not None:
        parts.append(
            f"Supersedes draft offer {supersedes} from an earlier reply in this thread; "
            "it was kept unchanged for history."
        )
    if pdf_sources:
        parts.extend(f"Quoted from {source}" for source in pdf_sources[:3])
    if defaulted_quantities:
        parts.append(
            "Review required: the supplier e-mail did not state a quantity for "
            f"{defaulted_quantities} line(s); quantity was set to 1 for review."
        )
    if quote.quote_reference:
        parts.append(f"Supplier quote reference: {quote.quote_reference}")
    if quote.lead_time_text:
        parts.append(f"Lead time: {quote.lead_time_text}")
    if quote.minimum_order_quantity:
        parts.append(f"MOQ: {quote.minimum_order_quantity}")
    if quote.payment_terms:
        parts.append(f"Payment terms: {quote.payment_terms}")
    if quote.quotation_validity:
        parts.append(f"Quotation validity: {quote.quotation_validity}")
    if evidence:
        parts.extend(["Source evidence:", evidence])
    return "\n".join(parts)[:8000]


def _offer_number(message_id: UUID) -> str:
    return f"DRAFT-{message_id.hex[:12].upper()}"


def _totals(lines: list[CustomerOfferLine]) -> tuple[Decimal, Decimal, Decimal]:
    total_net = q2(sum((line.total_net for line in lines), start=Decimal("0.00")))
    # Match CustomerOffer's rate-grouped VAT rule: aggregate the taxable base per
    # VAT rate first, then round the tax for that rate. Summing per-line VAT
    # first can differ by one cent and makes the strict offer schema reject the
    # auto-created draft.
    by_rate: dict[Decimal, Decimal] = {}
    for line in lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=Decimal("0.00")))
    return total_net, total_vat, q2(total_net + total_vat)


def _draft_offer(
    *,
    message: EmailMessage,
    tender: Tender,
    quote: ExtractedSupplierQuote,
    settings: Settings,
    actor: str,
    supersedes: str | None = None,
) -> CustomerOffer | None:
    lines, defaulted_quantities = _offer_lines(quote, tender)
    if not lines:
        return None
    total_net, total_vat, total_gross = _totals(lines)
    return CustomerOffer(
        offer_number=_offer_number(message.id),
        customer_name=tender.client_name[:256],
        customer_contact_email=tender.client_contact_email,
        customer_reference=tender.tender_number[:128],
        tender_id=tender.id,
        supplier_id=message.matched_supplier_id,
        status=CustomerOfferStatus.DRAFT,
        currency=Currency.EUR,
        lines=lines,
        margin_rate=Decimal("0"),
        total_net=total_net,
        vat_rate=tender.vat_rate,
        total_vat=total_vat,
        total_gross=total_gross,
        valid_until=quote_valid_until(
            quote.quotation_validity,
            default_days=settings.offer_validity_days,
        ),
        payment_terms=(quote.payment_terms or None) and quote.payment_terms[:256],
        delivery_terms=(quote.lead_time_text or None) and quote.lead_time_text[:256],
        owner=actor[:128] if actor else None,
        notes=_notes(
            message=message,
            quote=quote,
            defaulted_quantities=defaulted_quantities,
            supersedes=supersedes,
        ),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


async def _heal_supplier_link(
    offers: OfferRepository,
    *,
    offer: CustomerOffer,
    supplier_id: UUID | None,
) -> CustomerOffer:
    """Backfill the supplier on a draft created before the link existed."""

    if offer.supplier_id is not None or supplier_id is None:
        return offer
    healed = offer.model_copy(update={"supplier_id": supplier_id})
    stored = await offers.save(healed, commit=True)
    return stored.offer


async def _superseded_offer_number(
    session: AsyncSession,
    message: EmailMessage,
) -> str | None:
    """Find the draft created by an earlier reply in the same mail thread."""

    thread_id = message.provider_thread_id
    if not thread_id or message.matched_tender_id is None:
        return None
    statement = (
        select(CustomerOfferORM.offer_number)
        .join(EmailMessage, EmailMessage.draft_offer_id == CustomerOfferORM.id)
        .where(
            EmailMessage.account_id == message.account_id,
            EmailMessage.provider_thread_id == thread_id,
            EmailMessage.id != message.id,
            EmailMessage.direction == EmailDirection.INBOUND,
            EmailMessage.matched_tender_id == message.matched_tender_id,
            EmailMessage.received_at < message.received_at,
        )
        .order_by(EmailMessage.received_at.desc())
        .limit(1)
    )
    return (await session.execute(statement)).scalars().first()


async def create_draft_offer_from_quote(
    session: AsyncSession,
    *,
    message: EmailMessage,
    quote: ExtractedSupplierQuote,
    settings: Settings,
    actor: str,
    audit: AuditService | None = None,
) -> tuple[UUID | None, bool]:
    """Create or reuse one draft offer for a synced message.

    Returns ``(offer_id, created)``. The deterministic offer number and the
    message link guarantee that a resync cannot create a duplicate.
    """

    offers = OfferRepository(session)
    if message.draft_offer_id is not None:
        existing = await offers.get(message.draft_offer_id)
        if existing is not None:
            healed = await _heal_supplier_link(
                offers,
                offer=existing.offer,
                supplier_id=message.matched_supplier_id,
            )
            return healed.id, False

    number = _offer_number(message.id)
    existing = await offers.get_by_number(number)
    if existing is not None:
        healed = await _heal_supplier_link(
            offers,
            offer=existing.offer,
            supplier_id=message.matched_supplier_id,
        )
        message.draft_offer_id = healed.id
        await session.commit()
        return healed.id, False

    tender_id = message.matched_tender_id
    if tender_id is None:
        return None, False
    stored_tender: Any = await TenderRepository(session).get(tender_id)
    if stored_tender is None:
        return None, False
    supersedes = await _superseded_offer_number(session, message)
    offer = _draft_offer(
        message=message,
        tender=stored_tender.tender,
        quote=quote,
        settings=settings,
        actor=actor,
        supersedes=supersedes,
    )
    if offer is None:
        return None, False

    try:
        stored = await offers.save(offer, commit=False)
    except OfferRepositoryConflict:
        existing = await offers.get_by_number(number)
        if existing is None:
            await session.rollback()
            return None, False
        stored = existing

    message.draft_offer_id = stored.offer.id
    service = audit or AuditService(session)
    await service.append(
        event_type=AuditEventType.OFFER_DRAFT_CREATED_FROM_EMAIL,
        actor=actor,
        entity_type="customer_offer",
        entity_id=str(stored.offer.id),
        payload={
            "offer_number": stored.offer.offer_number,
            "email_message_id": str(message.id),
            "supplier_id": str(message.matched_supplier_id) if message.matched_supplier_id else None,
            "tender_id": str(tender_id),
            "line_count": len(stored.offer.lines),
            "total_net": str(stored.offer.total_net),
            "confidence": quote.confidence,
            "thread_id": message.provider_thread_id,
            "supersedes_offer_number": supersedes,
            "source_attachments": list(
                dict.fromkeys(
                    line.source for line in quote.line_items if line.source.startswith("PDF attachment:")
                )
            ),
        },
        commit=False,
    )
    await session.commit()
    return stored.offer.id, True
