"""PostgreSQL-backed tender repository."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import exists, false, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.models.enums import (
    Currency,
    DocumentAccessStatus,
    ProcurementProcedure,
    QualificationVerdict,
    TenderSourceFormat,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.orm import Tender as TenderORM
from src.models.orm import TenderItem as TenderItemORM
from src.models.orm import TenderQualification
from src.models.schemas import Tender, TenderItem
from src.parsers.gaeb_parser import parse_gaeb
from src.parsers.normalizers import normalize_unit_of_measure
from src.services.cpv_registry import normalize_cpv
from src.services.tender_dedup import tender_fingerprint

__all__ = ["StoredTender", "TenderRepository", "TenderRepositoryError", "build_manual_tender"]


class TenderRepositoryError(ValueError):
    """Raised when a tender cannot be persisted or loaded."""


@dataclass(frozen=True, slots=True)
class StoredTender:
    tender: Tender
    document: Any = None
    source_filename: str | None = None
    source_path: Path | None = None
    source_object: str | None = None
    document_access_status: str | None = None
    document_access_reason: str | None = None
    qualification: Any = None
    documents: tuple[Any, ...] = ()


def _normalize_manual_unit(raw: str | UnitOfMeasure | None) -> UnitOfMeasure:
    if isinstance(raw, UnitOfMeasure):
        return raw
    if not raw or not str(raw).strip():
        return UnitOfMeasure.STUECK
    cleaned = str(raw).strip()
    try:
        return UnitOfMeasure(cleaned.upper())
    except ValueError:
        pass
    normalized = normalize_unit_of_measure(cleaned)
    return normalized if normalized is not UnitOfMeasure.NOT_APPLICABLE else UnitOfMeasure.STUECK


def build_manual_tender(
    *,
    title: str,
    buyer_name: str,
    positions: Sequence[dict[str, Any]],
    owner: str | None = None,
    description: str | None = None,
    buyer_email: str | None = None,
    tender_number: str | None = None,
    source_portal: str = "MANUAL",
    source_reference: str | None = None,
    deadline_at: datetime | None = None,
    cpv_codes: Sequence[str] = (),
    bundesland: str | None = None,
    vat_rate: Decimal = Decimal("0.19"),
    currency: Currency = Currency.EUR,
    extra_metadata: dict[str, Any] | None = None,
) -> Tender:
    """Build a strict-validated MANUAL tender and its normalized positions."""

    now = datetime.now(UTC)
    tender_id = uuid4()
    prefix = "PRV" if source_portal == "PRIVATE_SECTOR" else "MAN"
    number = (tender_number or "").strip()[
        :64
    ] or f"{prefix}-{now.strftime('%Y%m%d')}-{tender_id.hex[:6].upper()}"
    if deadline_at is None:
        deadline = now + timedelta(days=14)
    elif deadline_at.tzinfo is None:
        deadline = deadline_at.replace(tzinfo=UTC)
    else:
        deadline = deadline_at.astimezone(UTC)

    normalized_cpvs: list[str] = []
    for raw_code in cpv_codes:
        parsed_code = normalize_cpv(str(raw_code))
        if parsed_code and parsed_code not in normalized_cpvs:
            normalized_cpvs.append(parsed_code)

    items: list[TenderItem] = []
    for index, raw_pos in enumerate(positions, start=1):
        pos_nr = str(raw_pos.get("pos_nr") or raw_pos.get("position_number") or index).strip()[:64] or str(
            index
        )
        short_text = str(raw_pos.get("short_text") or "").strip()[:512]
        long_text_raw = raw_pos.get("long_text")
        long_text = (
            str(long_text_raw).strip() if long_text_raw is not None and str(long_text_raw).strip() else None
        )
        quantity = raw_pos.get("quantity")
        if not isinstance(quantity, Decimal):
            quantity = Decimal(str(quantity))
        unit = _normalize_manual_unit(raw_pos.get("unit"))
        pos_cpv_raw = raw_pos.get("cpv_code")
        pos_cpv = normalize_cpv(str(pos_cpv_raw)) if pos_cpv_raw else None
        if pos_cpv and pos_cpv not in normalized_cpvs:
            normalized_cpvs.append(pos_cpv)
        items.append(
            TenderItem(
                tender_id=tender_id,
                position_number=pos_nr,
                short_text=short_text,
                long_text=long_text,
                quantity=quantity,
                unit=unit,
                cpv_code=pos_cpv,
            )
        )

    metadata: dict[str, Any] = {"source_portal": source_portal}
    if bundesland and bundesland.strip():
        metadata["bundesland"] = bundesland.strip()[:64]
    if extra_metadata:
        metadata.update(extra_metadata)

    return Tender(
        id=tender_id,
        tender_number=number,
        title=title.strip()[:512],
        description=description.strip() if description and description.strip() else None,
        client_name=buyer_name.strip()[:256],
        client_contact_email=buyer_email.strip() if buyer_email and buyer_email.strip() else None,
        procedure=ProcurementProcedure.DIRECT_AWARD,
        source_format=TenderSourceFormat.MANUAL,
        source_reference=(source_reference or source_portal)[:256],
        owner=owner[:128] if owner else None,
        cpv_codes=normalized_cpvs,
        publication_date=date.today(),
        published_at=now,
        submission_deadline=deadline,
        currency=currency,
        status=TenderStatus.PUBLISHED,
        vat_rate=vat_rate,
        items=items,
        metadata=metadata,
        created_at=now,
        updated_at=now,
    )


def _item_to_orm(item: TenderItem, tender_id: UUID) -> TenderItemORM:
    return TenderItemORM(
        id=item.id,
        tender_id=tender_id,
        position_number=item.position_number,
        lot=item.lot,
        short_text=item.short_text,
        long_text=item.long_text,
        quantity=item.quantity,
        unit=item.unit,
        glove_size=item.glove_size,
        material=item.material,
        color=item.color,
        thickness_mm=item.thickness_mm,
        dimensions=item.dimensions,
        pack_size=item.pack_size,
        packs_per_carton=item.packs_per_carton,
        packaging_description=item.packaging_description,
        delivery_location=item.delivery_location,
        requested_delivery_date=item.requested_delivery_date,
        cpv_code=item.cpv_code,
        is_alternative_allowed=item.is_alternative_allowed,
        notes=item.notes,
        source_reference=item.source_reference,
        attributes=dict(item.attributes),
    )


def _item_to_schema(item: TenderItemORM) -> TenderItem:
    return TenderItem(
        id=item.id,
        tender_id=item.tender_id,
        position_number=item.position_number,
        lot=item.lot,
        short_text=item.short_text,
        long_text=item.long_text,
        quantity=item.quantity,
        unit=item.unit,
        glove_size=item.glove_size,
        material=item.material,
        color=item.color,
        thickness_mm=item.thickness_mm,
        dimensions=item.dimensions,
        pack_size=item.pack_size,
        packs_per_carton=item.packs_per_carton,
        packaging_description=item.packaging_description,
        delivery_location=item.delivery_location,
        requested_delivery_date=item.requested_delivery_date,
        cpv_code=item.cpv_code,
        is_alternative_allowed=item.is_alternative_allowed,
        notes=item.notes,
        source_reference=item.source_reference,
        attributes=dict(item.attributes or {}),
    )


def tender_to_orm(tender: Tender, *, dedup_hash: str | None = None) -> TenderORM:
    """Map a strict schema tender to its SQLAlchemy row graph."""

    orm = TenderORM(
        id=tender.id,
        tender_number=tender.tender_number,
        title=tender.title,
        description=tender.description,
        client_name=tender.client_name,
        client_contact_email=str(tender.client_contact_email) if tender.client_contact_email else None,
        procedure=tender.procedure,
        source_format=tender.source_format,
        source_reference=tender.source_reference,
        documents_url=tender.documents_url,
        owner=tender.owner,
        dedup_hash=dedup_hash,
        cpv_codes=list(tender.cpv_codes),
        publication_date=tender.publication_date,
        published_at=tender.published_at,
        questions_deadline_at=tender.questions_deadline_at,
        bid_opening_at=tender.bid_opening_at,
        contract_start_at=tender.contract_start_at,
        contract_end_at=tender.contract_end_at,
        submission_deadline=tender.submission_deadline,
        currency=tender.currency,
        status=tender.status,
        vat_rate=tender.vat_rate,
        metadata_json=dict(tender.metadata),
        created_at=tender.created_at,
        updated_at=tender.updated_at,
    )
    orm.items = [_item_to_orm(item, tender.id) for item in tender.items]
    return orm


def orm_to_tender(orm: TenderORM) -> Tender:
    """Map a loaded SQLAlchemy tender graph back to the strict schema."""

    return Tender(
        id=orm.id,
        tender_number=orm.tender_number,
        title=orm.title,
        description=orm.description,
        client_name=orm.client_name,
        client_contact_email=orm.client_contact_email,
        procedure=orm.procedure,
        source_format=orm.source_format,
        source_reference=orm.source_reference,
        documents_url=orm.documents_url,
        owner=orm.owner,
        cpv_codes=list(orm.cpv_codes or []),
        publication_date=orm.publication_date,
        published_at=orm.published_at,
        questions_deadline_at=orm.questions_deadline_at,
        bid_opening_at=orm.bid_opening_at,
        contract_start_at=orm.contract_start_at,
        contract_end_at=orm.contract_end_at,
        submission_deadline=orm.submission_deadline,
        currency=orm.currency,
        status=orm.status,
        vat_rate=orm.vat_rate,
        items=[_item_to_schema(item) for item in orm.items],
        metadata=dict(orm.metadata_json or {}),
        created_at=orm.created_at,
        updated_at=orm.updated_at,
    )


def _cpv_condition(prefixes: Sequence[str]) -> Any:
    """Match a stored JSONB CPV array by exact eight-digit base or family prefix."""

    cleaned = [prefix for prefix in prefixes if prefix]
    if not cleaned:
        return false()
    element = func.jsonb_array_elements_text(TenderORM.cpv_codes).table_valued("value").alias("cpv_filter")
    digits = func.regexp_replace(element.c.value, "[^0-9]", "", "g")
    matches = or_(*(digits.like(f"{prefix}%") for prefix in cleaned))
    return exists(select(1).select_from(element).where(matches).correlate(TenderORM))


_READINESS_VALUES = frozenset({"ready", "missing_documents", "missing_positions"})


def _readiness_conditions(readiness: str | None) -> list[Any]:
    """SQL filters for document/position completeness ('ready' requires both)."""

    if readiness not in _READINESS_VALUES:
        return []
    if readiness == "missing_documents":
        return [~TenderORM.documents.any()]
    if readiness == "missing_positions":
        return [~TenderORM.items.any()]
    return [TenderORM.documents.any(), TenderORM.items.any()]


class TenderRepository:
    """Persistence boundary for tender headers and their positions."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save(
        self,
        tender: Tender,
        *,
        source_filename: str | None = None,
        source_path: str | Path | None = None,
        source_object: str | None = None,
        document: Any = None,
        commit: bool = True,
    ) -> StoredTender:
        metadata = dict(tender.metadata)
        if source_filename:
            metadata["_source_filename"] = source_filename
        if source_path:
            metadata["_source_path"] = str(source_path)
        if source_object:
            metadata["_source_object"] = source_object
        stored_tender = tender.model_copy(update={"metadata": metadata})
        dedup_hash = (
            None
            if stored_tender.source_format is TenderSourceFormat.MANUAL
            else tender_fingerprint(stored_tender)
        )
        orm = tender_to_orm(stored_tender, dedup_hash=dedup_hash)
        self.session.add(orm)
        try:
            if commit:
                await self.session.commit()
            else:
                await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TenderRepositoryError(f"tender could not be stored: {exc}") from exc
        public_metadata = {key: value for key, value in metadata.items() if not key.startswith("_")}
        return StoredTender(
            tender=tender.model_copy(update={"metadata": public_metadata}),
            document=document,
            source_filename=source_filename,
            source_path=Path(source_path) if source_path else None,
            source_object=source_object,
        )

    async def get(self, tender_id: UUID) -> StoredTender | None:
        statement = select(TenderORM).where(TenderORM.id == tender_id).options(selectinload(TenderORM.items))
        orm = (await self.session.execute(statement)).scalars().first()
        return self._stored(orm) if orm is not None else None

    async def list_tenders(
        self,
        *,
        owner: str | None = None,
        status: TenderStatus | None = None,
        q: str | None = None,
        recommendation: str | None = None,
        readiness: str | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        hide_hard_blockers: bool = False,
        cpv_prefixes: Sequence[str] | None = None,
        sort_by: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StoredTender]:
        """List tenders with optional qualification filters."""

        statement = (
            select(TenderORM)
            .outerjoin(TenderQualification)
            .options(
                selectinload(TenderORM.items),
                selectinload(TenderORM.documents),
                selectinload(TenderORM.qualification),
            )
        )
        if owner is not None:
            statement = statement.where(or_(TenderORM.owner == owner, TenderORM.owner.is_(None)))
        if status is not None:
            statement = statement.where(TenderORM.status == status)
        if q is not None and q.strip():
            pattern = f"%{q.strip()}%"
            statement = statement.where(
                or_(
                    TenderORM.tender_number.ilike(pattern),
                    TenderORM.title.ilike(pattern),
                    TenderORM.client_name.ilike(pattern),
                )
            )
        if recommendation == "unscored":
            statement = statement.where(TenderQualification.id.is_(None))
        elif recommendation is not None:
            try:
                verdict = QualificationVerdict(recommendation.upper())
            except ValueError:
                verdict = None
            if verdict is not None:
                statement = statement.where(TenderQualification.verdict == verdict)
        for condition in _readiness_conditions(readiness):
            statement = statement.where(condition)
        if min_score is not None:
            statement = statement.where(TenderQualification.fit_score >= min_score)
        if max_score is not None:
            statement = statement.where(TenderQualification.fit_score <= max_score)
        if hide_hard_blockers:
            statement = statement.where(
                func.coalesce(func.jsonb_array_length(TenderQualification.hard_blockers), 0) == 0
            )
        if cpv_prefixes is not None:
            statement = statement.where(_cpv_condition(cpv_prefixes))
        if sort_by == "fit_score_desc":
            statement = statement.order_by(
                TenderQualification.fit_score.desc().nullslast(),
                TenderORM.created_at.desc(),
            )
        else:
            statement = statement.order_by(TenderORM.created_at.desc())
        statement = statement.offset(offset).limit(limit)
        rows = (await self.session.execute(statement)).scalars().all()
        return [self._stored(row, load_document=False) for row in rows]

    async def count(
        self,
        *,
        owner: str | None = None,
        status: TenderStatus | None = None,
        q: str | None = None,
        recommendation: str | None = None,
        readiness: str | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        hide_hard_blockers: bool = False,
        cpv_prefixes: Sequence[str] | None = None,
    ) -> int:
        statement = select(func.count()).select_from(TenderORM).outerjoin(TenderQualification)
        if owner is not None:
            statement = statement.where(or_(TenderORM.owner == owner, TenderORM.owner.is_(None)))
        if status is not None:
            statement = statement.where(TenderORM.status == status)
        if q is not None and q.strip():
            pattern = f"%{q.strip()}%"
            statement = statement.where(
                or_(
                    TenderORM.tender_number.ilike(pattern),
                    TenderORM.title.ilike(pattern),
                    TenderORM.client_name.ilike(pattern),
                )
            )
        if recommendation == "unscored":
            statement = statement.where(TenderQualification.id.is_(None))
        elif recommendation is not None:
            try:
                verdict = QualificationVerdict(recommendation.upper())
            except ValueError:
                verdict = None
            if verdict is not None:
                statement = statement.where(TenderQualification.verdict == verdict)
        for condition in _readiness_conditions(readiness):
            statement = statement.where(condition)
        if min_score is not None:
            statement = statement.where(TenderQualification.fit_score >= min_score)
        if max_score is not None:
            statement = statement.where(TenderQualification.fit_score <= max_score)
        if hide_hard_blockers:
            statement = statement.where(
                func.coalesce(func.jsonb_array_length(TenderQualification.hard_blockers), 0) == 0
            )
        if cpv_prefixes is not None:
            statement = statement.where(_cpv_condition(cpv_prefixes))
        return int((await self.session.execute(statement)).scalar_one())

    async def get_by_number(self, tender_number: str) -> StoredTender | None:
        """Look up a tender by its stable portal/tender number."""

        statement = (
            select(TenderORM)
            .where(TenderORM.tender_number == tender_number)
            .options(selectinload(TenderORM.items))
        )
        orm = (await self.session.execute(statement)).scalars().first()
        return self._stored(orm) if orm is not None else None

    async def get_by_dedup_hash(self, dedup_hash: str) -> StoredTender | None:
        """Look up the same notice syndicated under a different portal number."""

        statement = (
            select(TenderORM).where(TenderORM.dedup_hash == dedup_hash).options(selectinload(TenderORM.items))
        )
        orm = (await self.session.execute(statement)).scalars().first()
        return self._stored(orm) if orm is not None else None

    def _stored(self, orm: TenderORM, *, load_document: bool = True) -> StoredTender:
        tender = orm_to_tender(orm)
        metadata = dict(tender.metadata or {})
        source_path = metadata.get("_source_path")
        source_filename = metadata.get("_source_filename")
        source_object = metadata.get("_source_object")
        public_metadata = {key: value for key, value in metadata.items() if not key.startswith("_")}
        public_tender = tender.model_copy(update={"metadata": public_metadata})
        document = None
        path: Path | None = Path(source_path) if source_path else None
        if load_document and path is not None and path.suffix.lower() in {".x83", ".d83"} and path.is_file():
            try:
                document = parse_gaeb(path).document
            except Exception:
                document = None
        return StoredTender(
            tender=public_tender,
            document=document,
            source_filename=source_filename,
            source_path=path,
            source_object=source_object,
            document_access_status=(
                orm.document_access_status.value
                if getattr(orm, "document_access_status", None) is not None
                else None
            ),
            document_access_reason=getattr(orm, "document_access_reason", None),
            qualification=getattr(orm, "qualification", None),
            documents=tuple(getattr(orm, "documents", ()) or ()),
        )

    async def set_document_access_status(self, tender_id: UUID, status: DocumentAccessStatus) -> None:
        orm = await self.session.get(TenderORM, tender_id)
        if orm is None:
            return
        orm.document_access_status = status
        await self.session.commit()

    async def set_status(self, tender_id: UUID, status: TenderStatus) -> bool:
        """Set a tender's lifecycle status, e.g. AWARDED after an accepted offer."""

        orm = await self.session.get(TenderORM, tender_id)
        if orm is None:
            return False
        orm.status = status
        orm.updated_at = datetime.now(UTC)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TenderRepositoryError(f"tender {tender_id} status could not be updated: {exc}") from exc
        return True

    async def update_tender_fields(self, tender_id: UUID, values: dict[str, Any]) -> StoredTender | None:
        """Update whitelisted portal metadata/timeline fields and return the row."""

        allowed = {
            "documents_url",
            "published_at",
            "questions_deadline_at",
            "bid_opening_at",
            "contract_start_at",
            "contract_end_at",
            "document_access_status",
            "document_access_reason",
        }
        orm = await self.session.get(TenderORM, tender_id)
        if orm is None:
            return None
        for key, value in values.items():
            if key in allowed:
                setattr(orm, key, value)
        orm.updated_at = datetime.now(UTC)
        await self.session.commit()
        await self.session.refresh(orm)
        return self._stored(orm, load_document=False)

    async def set_owner(
        self,
        tender_id: UUID,
        owner: str,
        *,
        commit: bool = True,
    ) -> StoredTender:
        """Reassign a tender to another user without touching its positions."""

        statement = select(TenderORM).where(TenderORM.id == tender_id).options(selectinload(TenderORM.items))
        orm = (await self.session.execute(statement)).scalars().first()
        if orm is None:
            raise TenderRepositoryError(f"tender {tender_id} does not exist")

        orm.owner = owner
        orm.updated_at = datetime.now(UTC)
        try:
            if commit:
                await self.session.commit()
            else:
                await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TenderRepositoryError(f"tender owner could not be updated: {exc}") from exc
        return self._stored(orm)

    async def replace_items(
        self,
        tender_id: UUID,
        items: list[TenderItem],
        *,
        metadata_updates: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> StoredTender:
        """Replace a tender's parsed positions after attachment processing."""

        statement = select(TenderORM).where(TenderORM.id == tender_id).options(selectinload(TenderORM.items))
        orm = (await self.session.execute(statement)).scalars().first()
        if orm is None:
            raise TenderRepositoryError(f"tender {tender_id} does not exist")

        orm.items.clear()
        await self.session.flush()
        orm.items.extend(
            _item_to_orm(item.model_copy(update={"tender_id": tender_id}), tender_id) for item in items
        )
        if metadata_updates:
            metadata = dict(orm.metadata_json or {})
            metadata.update(metadata_updates)
            orm.metadata_json = metadata
        orm.updated_at = datetime.now(UTC)
        try:
            if commit:
                await self.session.commit()
            else:
                await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TenderRepositoryError(f"tender positions could not be replaced: {exc}") from exc
        return self._stored(orm)

    async def delete(self, tender_id: UUID) -> bool:
        orm = await self.session.get(TenderORM, tender_id)
        if orm is None:
            return False
        await self.session.delete(orm)
        await self.session.commit()
        return True
