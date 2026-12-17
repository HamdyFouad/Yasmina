"""PostgreSQL persistence for supplier quotations received through n8n."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.models.enums import SupplierQuoteStatus
from src.models.orm import PurchaseOrder as PurchaseOrderORM
from src.models.orm import Supplier as SupplierORM
from src.models.orm import SupplierQuote as SupplierQuoteORM
from src.models.orm import SupplierQuoteLine as SupplierQuoteLineORM
from src.models.orm import SupplierQuoteTier as SupplierQuoteTierORM
from src.models.orm import Tender as TenderORM
from src.models.orm import TenderItem as TenderItemORM
from src.models.schemas import PriceTier, SupplierQuote, SupplierQuoteLine
from src.services.quote_packaging import PACKAGING_CONVERSION_KEYS

_EDITABLE_QUOTE_STATUSES = {
    SupplierQuoteStatus.RECEIVED,
    SupplierQuoteStatus.NORMALIZED,
    SupplierQuoteStatus.VALIDATED,
}

__all__ = [
    "StoredSupplierQuote",
    "SupplierQuoteRepository",
    "SupplierQuoteRepositoryError",
    "quote_to_schema",
]


class SupplierQuoteRepositoryError(ValueError):
    """Raised when a callback quote cannot be persisted safely."""


@dataclass(frozen=True, slots=True)
class StoredSupplierQuote:
    quote_id: UUID
    created: bool
    updated: bool = True
    skipped_reason: str | None = None


def quote_to_schema(orm: SupplierQuoteORM) -> SupplierQuote:
    """Map a loaded quote graph back to the strict domain schema."""

    return SupplierQuote(
        id=orm.id,
        supplier_id=orm.supplier_id,
        supplier_name=orm.supplier_name,
        supplier_contact_email=orm.supplier_contact_email,
        quote_reference=orm.quote_reference,
        tender_id=orm.tender_id,
        status=orm.status,
        currency=orm.currency,
        valid_until=orm.valid_until,
        payment_terms=orm.payment_terms,
        incoterms=orm.incoterms,
        delivery_days=orm.delivery_days,
        notes=orm.notes,
        lines=[
            SupplierQuoteLine(
                id=line.id,
                supplier_quote_id=line.supplier_quote_id,
                line_number=line.line_number,
                description=line.description,
                tender_item_id=line.tender_item_id,
                material=line.material,
                color=line.color,
                glove_size=line.glove_size,
                quantity=line.quantity,
                unit=line.unit,
                unit_price_net=line.unit_price_net,
                moq=line.moq,
                tiers=[
                    PriceTier(min_quantity=tier.min_quantity, unit_price_net=tier.unit_price_net)
                    for tier in line.tiers
                ],
                pack_size=line.pack_size,
                gtin=line.gtin,
                delivery_days=line.delivery_days,
                notes=line.notes,
                attributes=dict(line.attributes or {}),
                is_accepted=line.is_accepted,
                accepted_at=line.accepted_at,
            )
            for line in orm.lines
        ],
        total_net=orm.total_net,
        accepted_at=orm.accepted_at,
        accepted_by=orm.accepted_by,
        source_document=orm.source_document,
        raw_extraction=dict(orm.raw_extraction or {}),
        created_at=orm.created_at,
        updated_at=orm.updated_at,
    )


class SupplierQuoteRepository:
    """Upsert-by-reference persistence for inbound supplier quotes."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _supplier(self, quote: SupplierQuote) -> SupplierORM:
        if quote.supplier_id is not None:
            supplier = (
                await self.session.execute(select(SupplierORM).where(SupplierORM.id == quote.supplier_id))
            ).scalar_one_or_none()
            if supplier is None:
                raise SupplierQuoteRepositoryError(f"supplier {quote.supplier_id} does not exist")
            return supplier

        supplier = (
            await self.session.execute(select(SupplierORM).where(SupplierORM.name == quote.supplier_name))
        ).scalar_one_or_none()
        if supplier is not None:
            return supplier

        supplier = SupplierORM(
            name=quote.supplier_name,
            email=str(quote.supplier_contact_email) if quote.supplier_contact_email else None,
        )
        self.session.add(supplier)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise SupplierQuoteRepositoryError("supplier could not be created") from exc
        return supplier

    async def _validate_references(self, quote: SupplierQuote) -> None:
        if quote.tender_id is not None:
            tender = (
                await self.session.execute(select(TenderORM.id).where(TenderORM.id == quote.tender_id))
            ).scalar_one_or_none()
            if tender is None:
                raise SupplierQuoteRepositoryError(f"tender {quote.tender_id} does not exist")

        item_ids = [line.tender_item_id for line in quote.lines if line.tender_item_id is not None]
        if item_ids:
            rows = (
                await self.session.execute(
                    select(TenderItemORM.id, TenderItemORM.tender_id).where(TenderItemORM.id.in_(item_ids))
                )
            ).all()
            item_tenders = {item_id: tender_id for item_id, tender_id in rows}
            missing = [str(item_id) for item_id in item_ids if item_id not in item_tenders]
            if missing:
                raise SupplierQuoteRepositoryError("unknown tender item(s): " + ", ".join(sorted(missing)))
            if quote.tender_id is None:
                raise SupplierQuoteRepositoryError(
                    "tender_id is required when quote lines reference tender items"
                )
            mismatched = [str(item_id) for item_id in item_ids if item_tenders[item_id] != quote.tender_id]
            if mismatched:
                raise SupplierQuoteRepositoryError(
                    "tender item(s) belong to a different tender: " + ", ".join(sorted(set(mismatched)))
                )

    def _line_orm(self, quote_id: UUID, line: SupplierQuoteLine) -> SupplierQuoteLineORM:
        return SupplierQuoteLineORM(
            id=line.id,
            supplier_quote_id=quote_id,
            line_number=line.line_number,
            description=line.description,
            tender_item_id=line.tender_item_id,
            material=line.material,
            color=line.color,
            glove_size=line.glove_size,
            quantity=line.quantity,
            unit=line.unit,
            unit_price_net=line.unit_price_net,
            moq=line.moq,
            pack_size=line.pack_size,
            gtin=line.gtin,
            delivery_days=line.delivery_days,
            notes=line.notes,
            attributes=dict(line.attributes),
            is_accepted=line.is_accepted,
            accepted_at=line.accepted_at,
            tiers=[
                SupplierQuoteTierORM(
                    min_quantity=tier.min_quantity,
                    unit_price_net=tier.unit_price_net,
                )
                for tier in line.tiers
            ],
        )

    def _orm(self, quote: SupplierQuote, supplier: SupplierORM) -> SupplierQuoteORM:
        orm = SupplierQuoteORM(
            id=quote.id,
            supplier_id=supplier.id,
            supplier_name=quote.supplier_name,
            supplier_contact_email=(
                str(quote.supplier_contact_email) if quote.supplier_contact_email else None
            ),
            quote_reference=quote.quote_reference,
            tender_id=quote.tender_id,
            status=quote.status,
            currency=quote.currency,
            valid_until=quote.valid_until,
            payment_terms=quote.payment_terms,
            incoterms=quote.incoterms,
            delivery_days=quote.delivery_days,
            notes=quote.notes,
            accepted_at=quote.accepted_at,
            accepted_by=quote.accepted_by,
            total_net=quote.total_net,
            source_document=quote.source_document,
            raw_extraction=dict(quote.raw_extraction),
        )
        for line in quote.lines:
            orm.lines.append(self._line_orm(quote.id, line))
        return orm

    async def get(self, quote_id: UUID) -> SupplierQuote | None:
        statement = (
            select(SupplierQuoteORM)
            .where(SupplierQuoteORM.id == quote_id)
            .options(selectinload(SupplierQuoteORM.lines).selectinload(SupplierQuoteLineORM.tiers))
        )
        orm = (await self.session.execute(statement)).scalars().first()
        return quote_to_schema(orm) if orm is not None else None

    async def list_for_tender(
        self,
        tender_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SupplierQuote]:
        statement = (
            select(SupplierQuoteORM)
            .where(SupplierQuoteORM.tender_id == tender_id)
            .options(selectinload(SupplierQuoteORM.lines).selectinload(SupplierQuoteLineORM.tiers))
            .order_by(SupplierQuoteORM.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = (await self.session.execute(statement)).scalars().all()
        return [quote_to_schema(row) for row in rows]

    async def count_for_tender(self, tender_id: UUID) -> int:
        statement = (
            select(func.count()).select_from(SupplierQuoteORM).where(SupplierQuoteORM.tender_id == tender_id)
        )
        return int((await self.session.execute(statement)).scalar_one())

    async def list_accepted_without_order(self) -> list[SupplierQuote]:
        statement = (
            select(SupplierQuoteORM)
            .outerjoin(
                PurchaseOrderORM,
                PurchaseOrderORM.supplier_quote_id == SupplierQuoteORM.id,
            )
            .where(
                SupplierQuoteORM.status == SupplierQuoteStatus.ACCEPTED,
                SupplierQuoteORM.supplier_id.is_not(None),
                PurchaseOrderORM.id.is_(None),
            )
            .options(selectinload(SupplierQuoteORM.lines).selectinload(SupplierQuoteLineORM.tiers))
            .order_by(SupplierQuoteORM.accepted_at.desc(), SupplierQuoteORM.created_at.desc())
        )
        rows = (await self.session.execute(statement)).scalars().all()
        return [quote_to_schema(row) for row in rows]

    async def accept(self, quote_id: UUID, *, actor: str) -> SupplierQuote:
        row = (
            await self.session.execute(
                select(SupplierQuoteORM)
                .where(SupplierQuoteORM.id == quote_id)
                .options(selectinload(SupplierQuoteORM.lines))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if row.status in {SupplierQuoteStatus.REJECTED, SupplierQuoteStatus.EXPIRED}:
            raise SupplierQuoteRepositoryError(f"supplier quote cannot be accepted from {row.status.value}")
        if row.status == SupplierQuoteStatus.ACCEPTED:
            loaded = await self.get(quote_id)
            if loaded is None:
                raise SupplierQuoteRepositoryError("supplier quote not found")
            return loaded
        now = datetime.now(UTC)
        row.status = SupplierQuoteStatus.ACCEPTED
        row.accepted_at = now
        row.accepted_by = actor
        for line in row.lines:
            line.is_accepted = True
            line.accepted_at = now
        await self.session.commit()
        loaded = await self.get(quote_id)
        if loaded is None:
            raise SupplierQuoteRepositoryError("supplier quote disappeared after acceptance")
        return loaded

    async def update(self, quote: SupplierQuote) -> SupplierQuote:
        """Update editable metadata and fully replace lines for a quote."""

        row = (
            await self.session.execute(
                select(SupplierQuoteORM)
                .where(SupplierQuoteORM.id == quote.id)
                .options(selectinload(SupplierQuoteORM.lines).selectinload(SupplierQuoteLineORM.tiers))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if row.status not in _EDITABLE_QUOTE_STATUSES:
            raise SupplierQuoteRepositoryError(f"supplier quote cannot be edited from {row.status.value}")

        await self._validate_references(quote)
        supplier_quote = quote
        if quote.supplier_name != row.supplier_name:
            supplier_quote = quote.model_copy(update={"supplier_id": None})
        supplier = await self._supplier(supplier_quote)

        conflict = (
            await self.session.execute(
                select(SupplierQuoteORM.id).where(
                    SupplierQuoteORM.supplier_id == supplier.id,
                    SupplierQuoteORM.quote_reference == quote.quote_reference,
                    SupplierQuoteORM.id != quote.id,
                )
            )
        ).scalar_one_or_none()
        if conflict is not None:
            raise SupplierQuoteRepositoryError(
                f"supplier quote reference {quote.quote_reference!r} conflicts with existing data"
            )

        row.supplier_id = supplier.id
        row.supplier_name = quote.supplier_name
        row.supplier_contact_email = (
            str(quote.supplier_contact_email) if quote.supplier_contact_email else None
        )
        row.quote_reference = quote.quote_reference
        row.currency = quote.currency
        row.valid_until = quote.valid_until
        row.payment_terms = quote.payment_terms
        row.incoterms = quote.incoterms
        row.delivery_days = quote.delivery_days
        row.notes = quote.notes
        row.total_net = quote.total_net
        row.raw_extraction = dict(quote.raw_extraction)
        row.updated_at = datetime.now(UTC)
        row.lines.clear()
        await self.session.flush()
        for line in quote.lines:
            row.lines.append(self._line_orm(row.id, line))
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise SupplierQuoteRepositoryError(
                f"supplier quote {quote.quote_reference!r} could not be updated"
            ) from exc
        await self.session.commit()
        loaded = await self.get(quote.id)
        if loaded is None:
            raise SupplierQuoteRepositoryError("supplier quote disappeared after update")
        return loaded

    async def reject(self, quote_id: UUID, *, reason: str | None = None) -> SupplierQuote:
        """Mark a non-accepted quote as rejected, recording an optional reason."""

        row = (
            await self.session.execute(
                select(SupplierQuoteORM)
                .where(SupplierQuoteORM.id == quote_id)
                .options(selectinload(SupplierQuoteORM.lines))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if row.status is SupplierQuoteStatus.ACCEPTED:
            raise SupplierQuoteRepositoryError("accepted supplier quote cannot be rejected")
        if row.status is SupplierQuoteStatus.REJECTED:
            if reason is not None and reason.strip():
                raw = dict(row.raw_extraction or {})
                raw["rejection_reason"] = reason.strip()
                row.raw_extraction = raw
                await self.session.commit()
            loaded = await self.get(quote_id)
            if loaded is None:
                raise SupplierQuoteRepositoryError("supplier quote not found")
            return loaded
        now = datetime.now(UTC)
        row.status = SupplierQuoteStatus.REJECTED
        row.accepted_at = None
        row.accepted_by = None
        raw = dict(row.raw_extraction or {})
        if reason is not None and reason.strip():
            raw["rejection_reason"] = reason.strip()
        else:
            raw.pop("rejection_reason", None)
        row.raw_extraction = raw
        row.updated_at = now
        for line in row.lines:
            line.is_accepted = False
            line.accepted_at = None
        await self.session.commit()
        loaded = await self.get(quote_id)
        if loaded is None:
            raise SupplierQuoteRepositoryError("supplier quote disappeared after rejection")
        return loaded

    async def delete(self, quote_id: UUID) -> None:
        """Delete a non-accepted quote that is not linked to a purchase order."""

        row = (
            await self.session.execute(
                select(SupplierQuoteORM).where(SupplierQuoteORM.id == quote_id).with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if row.status is SupplierQuoteStatus.ACCEPTED:
            raise SupplierQuoteRepositoryError("accepted supplier quote cannot be deleted")
        linked_order = (
            await self.session.execute(
                select(PurchaseOrderORM.id).where(PurchaseOrderORM.supplier_quote_id == quote_id)
            )
        ).scalar_one_or_none()
        if linked_order is not None:
            raise SupplierQuoteRepositoryError("supplier quote is linked to a purchase order")
        await self.session.delete(row)
        await self.session.commit()

    async def save(self, quote: SupplierQuote) -> StoredSupplierQuote:
        """Persist a quote, returning the existing row for a repeated reference."""

        await self._validate_references(quote)
        supplier = await self._supplier(quote)

        existing = (
            await self.session.execute(
                select(SupplierQuoteORM).where(
                    SupplierQuoteORM.supplier_id == supplier.id,
                    SupplierQuoteORM.quote_reference == quote.quote_reference,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return StoredSupplierQuote(quote_id=existing.id, created=False)

        self.session.add(self._orm(quote, supplier))
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise SupplierQuoteRepositoryError(
                f"supplier quote {quote.quote_reference!r} conflicts with existing data"
            ) from exc
        return StoredSupplierQuote(quote_id=quote.id, created=True)

    async def upsert_from_email(
        self,
        quote: SupplierQuote,
        *,
        existing_quote_id: UUID | None = None,
        email_message_id: str | None = None,
    ) -> StoredSupplierQuote:
        """Create or idempotently update a supplier quote extracted from an e-mail."""

        await self._validate_references(quote)
        supplier = await self._supplier(quote)

        existing: SupplierQuoteORM | None = None
        if existing_quote_id is not None:
            existing = (
                await self.session.execute(
                    select(SupplierQuoteORM)
                    .where(SupplierQuoteORM.id == existing_quote_id)
                    .options(selectinload(SupplierQuoteORM.lines).selectinload(SupplierQuoteLineORM.tiers))
                )
            ).scalar_one_or_none()

        if existing is None:
            by_ref = (
                await self.session.execute(
                    select(SupplierQuoteORM)
                    .where(
                        SupplierQuoteORM.supplier_id == supplier.id,
                        SupplierQuoteORM.quote_reference == quote.quote_reference,
                    )
                    .options(selectinload(SupplierQuoteORM.lines).selectinload(SupplierQuoteLineORM.tiers))
                )
            ).scalar_one_or_none()
            if by_ref is not None:
                same_message = (
                    email_message_id is not None
                    and str((by_ref.raw_extraction or {}).get("email_message_id") or "") == email_message_id
                )
                if same_message:
                    existing = by_ref
                elif email_message_id:
                    suffix = email_message_id.replace("-", "")[:8].upper()
                    disambiguated = f"{quote.quote_reference[:118]}-{suffix}"[:128]
                    quote = quote.model_copy(update={"quote_reference": disambiguated})

        if existing is not None:
            if existing.status in {
                SupplierQuoteStatus.ACCEPTED,
                SupplierQuoteStatus.REJECTED,
                SupplierQuoteStatus.EXPIRED,
            }:
                # Accepted, rejected and expired quotes are immutable commercial
                # baselines; a later e-mail re-parse must preserve them.
                status_label = existing.status.value.lower()
                return StoredSupplierQuote(
                    quote_id=existing.id,
                    created=False,
                    updated=False,
                    skipped_reason=(f"{status_label} supplier quote is immutable and was not overwritten"),
                )
            existing_by_number = {line.line_number: line for line in existing.lines}
            existing_by_tender: dict[tuple[str, str], SupplierQuoteLineORM] = {}
            existing_by_tender_item: dict[str, SupplierQuoteLineORM] = {}
            for existing_line in existing.lines:
                if existing_line.tender_item_id is not None:
                    existing_by_tender[
                        (
                            str(existing_line.tender_item_id),
                            " ".join(existing_line.description.casefold().split()),
                        )
                    ] = existing_line
                    tender_key = str(existing_line.tender_item_id)
                    if tender_key in existing_by_tender_item:
                        # Ambiguous (multiple lines for one position): only
                        # use the position fallback when it is unique.
                        existing_by_tender_item.pop(tender_key, None)
                    else:
                        existing_by_tender_item[tender_key] = existing_line
            now = datetime.now(UTC)
            existing.supplier_id = supplier.id
            existing.supplier_name = quote.supplier_name
            existing.supplier_contact_email = (
                str(quote.supplier_contact_email) if quote.supplier_contact_email else None
            )
            existing.tender_id = quote.tender_id
            existing.currency = quote.currency
            existing.valid_until = quote.valid_until
            existing.payment_terms = quote.payment_terms
            existing.incoterms = quote.incoterms
            existing.delivery_days = quote.delivery_days
            if quote.notes is not None:
                existing.notes = quote.notes
            existing.total_net = quote.total_net
            existing.source_document = quote.source_document
            existing.raw_extraction = dict(quote.raw_extraction)
            existing.updated_at = now
            existing.lines.clear()
            await self.session.flush()
            for line in quote.lines:
                matched: SupplierQuoteLineORM | None = None
                if line.tender_item_id is not None:
                    matched = existing_by_tender.get(
                        (
                            str(line.tender_item_id),
                            " ".join(line.description.casefold().split()),
                        )
                    )
                    if matched is None:
                        matched = existing_by_tender_item.get(str(line.tender_item_id))
                if matched is None:
                    matched = existing_by_number.get(line.line_number)
                attributes = dict(line.attributes)
                if matched is not None:
                    for key in PACKAGING_CONVERSION_KEYS:
                        if key in (matched.attributes or {}) and matched.attributes[key] is not None:
                            attributes[key] = matched.attributes[key]
                existing.lines.append(
                    SupplierQuoteLineORM(
                        id=line.id,
                        supplier_quote_id=existing.id,
                        line_number=line.line_number,
                        description=line.description,
                        tender_item_id=line.tender_item_id,
                        material=line.material,
                        color=line.color,
                        glove_size=line.glove_size,
                        quantity=line.quantity,
                        unit=line.unit,
                        unit_price_net=line.unit_price_net,
                        moq=line.moq,
                        pack_size=line.pack_size,
                        gtin=line.gtin,
                        delivery_days=line.delivery_days,
                        notes=line.notes,
                        attributes=attributes,
                        is_accepted=False,
                        accepted_at=None,
                        tiers=[
                            SupplierQuoteTierORM(
                                min_quantity=tier.min_quantity,
                                unit_price_net=tier.unit_price_net,
                            )
                            for tier in line.tiers
                        ],
                    )
                )
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise SupplierQuoteRepositoryError(
                    f"supplier quote {quote.quote_reference!r} could not be updated"
                ) from exc
            return StoredSupplierQuote(quote_id=existing.id, created=False)

        self.session.add(self._orm(quote, supplier))
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise SupplierQuoteRepositoryError(
                f"supplier quote {quote.quote_reference!r} conflicts with existing data"
            ) from exc
        return StoredSupplierQuote(quote_id=quote.id, created=True)
