"""Create idempotent draft offers from extracted supplier e-mails."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.models.email_quotes import ExtractedQuoteLine, ExtractedSupplierQuote
from src.models.enums import (
    AuditEventType,
    Currency,
    CustomerOfferStatus,
    EmailDirection,
    SupplierQuoteStatus,
    UnitOfMeasure,
)
from src.models.orm import CustomerOffer as CustomerOfferORM
from src.models.orm import EmailMessage
from src.models.orm import Supplier as SupplierORM
from src.models.schemas import (
    CustomerOffer,
    CustomerOfferLine,
    PriceTier,
    SupplierQuote,
    SupplierQuoteLine,
    Tender,
    TenderItem,
    q2,
    q4,
)
from src.repositories.offer_repository import OfferRepository, OfferRepositoryConflict
from src.repositories.supplier_quote_repository import SupplierQuoteRepository
from src.repositories.tender_repository import TenderRepository
from src.services.audit_service import AuditService
from src.services.email_quote_parser import quote_valid_until

__all__ = [
    "SupplierQuoteUpsertResult",
    "create_draft_offer_from_quote",
    "upsert_supplier_quote_from_email",
]


class SupplierQuoteUpsertResult:
    """Result of an email quote upsert that still unpacks as ``(id, created)``."""

    __slots__ = ("quote_id", "created", "updated", "skipped_reason")

    def __init__(
        self,
        quote_id: UUID | None,
        created: bool,
        *,
        updated: bool = True,
        skipped_reason: str | None = None,
    ) -> None:
        self.quote_id = quote_id
        self.created = created
        self.updated = updated
        self.skipped_reason = skipped_reason

    def __iter__(self) -> Any:
        yield self.quote_id
        yield self.created

    def __len__(self) -> int:
        return 2

    def __getitem__(self, index: int) -> UUID | bool | None:
        return (self.quote_id, self.created)[index]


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


_MOQ_NUMBER_RE = re.compile(r"(\d+(?:[.,]\d+)?)")


def _parse_moq(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    match = _MOQ_NUMBER_RE.search(raw)
    if match is None:
        return None
    return _decimal(match.group(1))


def _currency(raw: str | None, fallback: Currency) -> Currency:
    if not raw:
        return fallback
    cleaned = raw.strip().upper()
    if cleaned == "€":
        return Currency.EUR
    try:
        return Currency(cleaned)
    except ValueError:
        return fallback


def _supplier_quote_reference(message: EmailMessage, quote: ExtractedSupplierQuote) -> str:
    if quote.quote_reference and quote.quote_reference.strip():
        return quote.quote_reference.strip()[:128]
    return f"EMAIL-{message.id.hex[:12].upper()}"


def _email_tiers(line: ExtractedQuoteLine) -> list[PriceTier]:
    tiers: list[PriceTier] = []
    parsed: list[tuple[Decimal, Decimal]] = []
    for tier in line.volume_tiers:
        minimum = _decimal(tier.min_quantity)
        if minimum is None:
            continue
        price = _decimal(tier.unit_price_net)
        parsed.append((minimum, price if price is not None else Decimal(0)))
    previous = Decimal(0)
    for minimum, price in sorted(parsed, key=lambda pair: pair[0]):
        if minimum <= previous:
            continue
        tiers.append(PriceTier(min_quantity=q4(minimum), unit_price_net=q4(price)))
        previous = minimum
    return tiers


def _supplier_quote_lines(
    quote: ExtractedSupplierQuote,
    tender: Tender,
    quote_id: UUID,
) -> tuple[list[SupplierQuoteLine], int]:
    lines: list[SupplierQuoteLine] = []
    defaulted_quantities = 0
    quote_moq = _parse_moq(quote.minimum_order_quantity)
    single_item = tender.items[0] if len(tender.items) == 1 else None

    for index, line in enumerate(quote.line_items, start=1):
        tender_item = _tender_item_for(line, tender)
        if tender_item is None and single_item is not None and len(quote.line_items) == 1:
            tender_item = single_item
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
            if total is not None and quantity > 0:
                price = total / quantity
        if price is None:
            continue
        unit_price = q4(price)
        line_moq = _parse_moq(line.minimum_order_quantity) or quote_moq
        line_notes_parts: list[str] = []
        if line.source:
            line_notes_parts.append(f"Source: {line.source}")
        if line.lead_time_text:
            line_notes_parts.append(f"Lead time: {line.lead_time_text}")
        lines.append(
            SupplierQuoteLine(
                supplier_quote_id=quote_id,
                line_number=len(lines) + 1,
                description=(line.description or f"Position {index}")[:512],
                tender_item_id=tender_item.id if tender_item is not None else None,
                quantity=quantity,
                unit=unit,
                unit_price_net=unit_price,
                moq=line_moq,
                pack_size=line.pack_size,
                tiers=_email_tiers(line),
                delivery_days=quote.lead_time_days,
                notes="; ".join(line_notes_parts)[:4000] if line_notes_parts else None,
                attributes={
                    "source": line.source,
                    "position_number": line.position_number,
                },
            )
        )

    if lines:
        return lines, defaulted_quantities

    total = _decimal(quote.total_amount_net)
    if total is None:
        return [], 0
    return [
        SupplierQuoteLine(
            supplier_quote_id=quote_id,
            line_number=1,
            description=f"Supplier quotation total – {tender.tender_number}"[:512],
            tender_item_id=single_item.id if single_item is not None else None,
            quantity=Decimal("1"),
            unit=single_item.unit if single_item is not None else UnitOfMeasure.NOT_APPLICABLE,
            unit_price_net=q4(total),
            moq=quote_moq,
            delivery_days=quote.lead_time_days,
            notes=f"Lead time: {quote.lead_time_text}"[:4000] if quote.lead_time_text else None,
            attributes={"source": "email_total"},
        )
    ], 0


async def upsert_supplier_quote_from_email(
    session: AsyncSession,
    *,
    message: EmailMessage,
    quote: ExtractedSupplierQuote,
    settings: Settings,
    actor: str,
    audit: AuditService | None = None,
) -> SupplierQuoteUpsertResult:
    """Create or idempotently update a SupplierQuote from a parsed supplier e-mail.

    Returns a result object that also unpacks as ``(supplier_quote_id, created)``
    and exposes ``updated``/``skipped_reason`` for the re-parse endpoint. Re-parsing
    the same message updates the linked ``SupplierQuote`` in place rather than
    duplicating rows or creating a 0%-margin ``CustomerOffer`` draft.
    """

    tender_id = message.matched_tender_id
    if tender_id is None:
        return SupplierQuoteUpsertResult(None, False, updated=False)
    stored_tender: Any = await TenderRepository(session).get(tender_id)
    if stored_tender is None:
        return SupplierQuoteUpsertResult(None, False, updated=False)

    tender: Tender = stored_tender.tender
    quote_id = message.supplier_quote_id or uuid4()
    lines, defaulted_quantities = _supplier_quote_lines(quote, tender, quote_id)
    if not lines:
        return SupplierQuoteUpsertResult(None, False, updated=False)

    supplier_name = (message.from_name or message.from_email or "Email Supplier").strip()[:256]
    if message.matched_supplier_id is not None:
        supplier_row = await session.get(SupplierORM, message.matched_supplier_id)
        if supplier_row is not None and supplier_row.name.strip():
            supplier_name = supplier_row.name.strip()[:256]

    pdf_sources = list(
        dict.fromkeys(line.source for line in quote.line_items if line.source.startswith("PDF attachment:"))
    )
    computed_total = q2(sum((line.quantity * line.unit_price_net for line in lines), start=Decimal("0.00")))
    supplier_quote = SupplierQuote(
        id=quote_id,
        supplier_id=message.matched_supplier_id,
        supplier_name=supplier_name,
        supplier_contact_email=message.from_email,
        quote_reference=_supplier_quote_reference(message, quote),
        tender_id=tender.id,
        status=SupplierQuoteStatus.RECEIVED,
        currency=_currency(quote.currency, tender.currency),
        valid_until=quote_valid_until(
            quote.quotation_validity,
            default_days=settings.offer_validity_days,
        ),
        payment_terms=(quote.payment_terms or None) and quote.payment_terms[:256],
        incoterms=(quote.incoterms or None) and quote.incoterms[:32],
        delivery_days=quote.lead_time_days,
        lines=lines,
        total_net=computed_total,
        source_document=(pdf_sources[0] if pdf_sources else f"email:{message.id}")[:256],
        raw_extraction={
            "source": "email",
            "email_message_id": str(message.id),
            "provider_thread_id": message.provider_thread_id,
            "subject": message.subject,
            "confidence": quote.confidence,
            "lead_time_text": quote.lead_time_text,
            "quotation_validity": quote.quotation_validity,
            "incoterms": quote.incoterms,
            "defaulted_quantities": defaulted_quantities,
            "source_evidence": list(quote.source_evidence[:8]),
            "source_attachments": pdf_sources[:5],
        },
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    quotes_repo = SupplierQuoteRepository(session)
    stored = await quotes_repo.upsert_from_email(
        supplier_quote,
        existing_quote_id=message.supplier_quote_id,
        email_message_id=str(message.id),
    )
    message.supplier_quote_id = stored.quote_id
    updated = bool(getattr(stored, "updated", True))
    skipped_reason = getattr(stored, "skipped_reason", None)
    if stored.created:
        action = "created"
    elif not updated:
        status_word = (skipped_reason or "immutable").split()[0].lower()
        action = f"skipped_{status_word}"
    else:
        action = "updated"

    service = audit or AuditService(session)
    await service.append(
        event_type=AuditEventType.SUPPLIER_QUOTE_INGESTED,
        actor=actor,
        entity_type="supplier_quote",
        entity_id=str(stored.quote_id),
        payload={
            "source": "email",
            "action": action,
            "skipped_reason": skipped_reason,
            "email_message_id": str(message.id),
            "supplier_id": str(message.matched_supplier_id) if message.matched_supplier_id else None,
            "tender_id": str(tender_id),
            "quote_reference": supplier_quote.quote_reference,
            "line_count": len(lines),
            "total_net": str(computed_total),
            "confidence": quote.confidence,
            "source_attachments": pdf_sources[:5],
        },
        commit=False,
    )
    await session.commit()
    return SupplierQuoteUpsertResult(
        stored.quote_id,
        stored.created,
        updated=updated,
        skipped_reason=skipped_reason,
    )
