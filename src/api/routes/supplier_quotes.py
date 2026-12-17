"""Supplier-quote reads and dashboard-created manual quotations."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    get_audit_service,
    get_session,
    get_supplier_quote_repository,
    get_tender_repository,
    require_roles,
)
from src.api.schemas import (
    ManualSupplierQuotePayload,
    SupplierQuoteRejectPayload,
    SupplierQuoteUpdatePayload,
)
from src.api.security import Principal, Role
from src.models.enums import AuditEventType, GloveSize, SupplierQuoteStatus
from src.models.schemas import PriceTier, SupplierQuote, SupplierQuoteLine, q2
from src.repositories.supplier_quote_repository import (
    SupplierQuoteRepository,
    SupplierQuoteRepositoryError,
)
from src.repositories.tender_repository import StoredTender, TenderRepository
from src.services.audit_service import AuditService, AuditServiceError
from src.services.quote_packaging import merge_packaging_attributes

__all__ = ["router"]

logger = logging.getLogger("yasmina.api.supplier_quotes")

router = APIRouter(prefix="/supplier-quotes", tags=["supplier-quotes"])


def _is_sales_only(principal: Principal) -> bool:
    return principal.has_any((Role.SALES,)) and not principal.has_any(
        (Role.ADMIN, Role.VIEWER, Role.APPROVER)
    )


def _ensure_tender_access(tender: StoredTender, principal: Principal, action: str = "read") -> None:
    if _is_sales_only(principal) and tender.tender.owner is not None and tender.tender.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"sales users may only {action} quotes for their own tenders",
        )


async def _ensure_quote_access(
    quote: SupplierQuote,
    tenders: TenderRepository,
    principal: Principal,
    action: str,
) -> None:
    if not _is_sales_only(principal):
        return
    if quote.tender_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"sales users may only {action} quotes for their own tenders",
        )
    stored = await tenders.get(quote.tender_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tender not found")
    _ensure_tender_access(stored, principal, action)


def _repository_http_error(exc: SupplierQuoteRepositoryError) -> HTTPException:
    message = str(exc)
    code = status.HTTP_404_NOT_FOUND if "not found" in message else status.HTTP_409_CONFLICT
    return HTTPException(status_code=code, detail=message)


def _quote_payload(quote: SupplierQuote) -> dict[str, Any]:
    raw_source = str(quote.raw_extraction.get("source", "")).lower()
    if raw_source in {"dashboard", "manual"}:
        source = "DASHBOARD"
    elif raw_source == "email":
        source = "EMAIL"
    else:
        source = "N8N"
    return {
        **quote.model_dump(mode="json"),
        "source": source,
        "line_count": len(quote.lines),
    }


@router.get("")
async def list_supplier_quotes(
    tender_id: UUID = Query(...),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """List supplier quotes for a tender with their comparison fields."""

    stored = await tenders.get(tender_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tender not found")
    _ensure_tender_access(stored, principal)
    quotes = await repository.list_for_tender(tender_id, limit=limit, offset=offset)
    total = await repository.count_for_tender(tender_id)
    return {
        "quotes": [_quote_payload(quote) for quote in quotes],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{quote_id}")
async def get_supplier_quote(
    quote_id: UUID,
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Read one supplier quote, including its priced lines."""

    quote = await repository.get(quote_id)
    if quote is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier quote not found")
    await _ensure_quote_access(quote, tenders, principal, "read")
    return {"quote": _quote_payload(quote)}


@router.post("/{quote_id}/accept")
async def accept_supplier_quote(
    quote_id: UUID,
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Accept a supplier quote and all of its lines for PO generation."""

    existing = await repository.get(quote_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier quote not found")
    await _ensure_quote_access(existing, tenders, principal, "accept")

    try:
        quote = await repository.accept(quote_id, actor=principal.sub)
    except SupplierQuoteRepositoryError as exc:
        raise _repository_http_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SUPPLIER_QUOTE_ACCEPTED,
        actor=principal.sub,
        entity_type="supplier_quote",
        entity_id=str(quote.id),
        payload={
            "tender_id": str(quote.tender_id) if quote.tender_id else None,
            "quote_reference": quote.quote_reference,
            "line_count": len(quote.lines),
        },
    )
    return {"quote": _quote_payload(quote)}


@router.patch("/{quote_id}")
async def update_supplier_quote(
    quote_id: UUID,
    payload: SupplierQuoteUpdatePayload,
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Edit an open supplier quote and optionally replace its lines."""

    existing = await repository.get(quote_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier quote not found")
    await _ensure_quote_access(existing, tenders, principal, "edit")
    if existing.status not in {
        SupplierQuoteStatus.RECEIVED,
        SupplierQuoteStatus.NORMALIZED,
        SupplierQuoteStatus.VALIDATED,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"supplier quote cannot be edited from {existing.status.value}",
        )

    updates = payload.model_dump(exclude_unset=True)
    updates.pop("lines", None)
    for required_field in ("supplier_name", "quote_reference", "currency"):
        if required_field in updates and updates[required_field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{required_field} must not be null",
            )
    if "supplier_contact_email" in updates and updates["supplier_contact_email"] is not None:
        updates["supplier_contact_email"] = str(updates["supplier_contact_email"])
    lines_payload = payload.lines
    if lines_payload is None and not updates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="no editable supplier quote fields were supplied",
        )

    total_net: Decimal | None
    if lines_payload is not None:
        tender_item_ids: set[UUID] = set()
        if existing.tender_id is not None:
            stored = await tenders.get(existing.tender_id)
            if stored is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tender not found")
            tender_item_ids = {item.id for item in stored.tender.items}
        unknown = sorted(
            str(line.tender_item_id)
            for line in lines_payload
            if line.tender_item_id is not None and line.tender_item_id not in tender_item_ids
        )
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="quote line references unknown tender item(s): " + ", ".join(unknown),
            )
        existing_by_number = {line.line_number: line for line in existing.lines}
        lines = []
        for line in lines_payload:
            existing_line = existing_by_number.get(line.line_number)
            try:
                lines.append(
                    SupplierQuoteLine(
                        id=existing_line.id if existing_line is not None else uuid4(),
                        supplier_quote_id=existing.id,
                        line_number=line.line_number,
                        description=line.description,
                        tender_item_id=line.tender_item_id,
                        material=existing_line.material if existing_line is not None else None,
                        color=existing_line.color if existing_line is not None else None,
                        glove_size=(
                            existing_line.glove_size
                            if existing_line is not None
                            else GloveSize.NOT_APPLICABLE
                        ),
                        quantity=line.quantity,
                        unit=line.unit,
                        unit_price_net=line.unit_price_net,
                        moq=line.moq,
                        tiers=[
                            PriceTier(
                                min_quantity=tier.min_quantity,
                                unit_price_net=tier.unit_price_net,
                            )
                            for tier in line.volume_tiers
                        ],
                        pack_size=line.pack_size,
                        gtin=existing_line.gtin if existing_line is not None else None,
                        delivery_days=line.delivery_days,
                        notes=line.notes,
                        attributes=(
                            merge_packaging_attributes(existing_line.attributes, line.attributes)
                            if existing_line is not None and line.attributes is not None
                            else (
                                dict(line.attributes)
                                if line.attributes is not None
                                else (dict(existing_line.attributes) if existing_line is not None else {})
                            )
                        ),
                        is_accepted=existing_line.is_accepted if existing_line is not None else False,
                        accepted_at=existing_line.accepted_at if existing_line is not None else None,
                    )
                )
            except ValidationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"invalid supplier quote line {line.line_number}: {exc}",
                ) from exc
        total_net = q2(
            sum(
                (line.quantity * line.unit_price_net for line in lines),
                start=Decimal("0.00"),
            )
        )
    else:
        lines = existing.lines
        total_net = existing.total_net

    data = existing.model_dump()
    data.update(updates)
    if "supplier_name" in updates and updates["supplier_name"] != existing.supplier_name:
        data["supplier_id"] = None
    data["lines"] = [line.model_dump() for line in lines]
    data["total_net"] = total_net
    data["updated_at"] = datetime.now(UTC)
    try:
        updated_quote = SupplierQuote.model_validate(data)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"invalid supplier quote update: {exc}",
        ) from exc

    try:
        quote = await repository.update(updated_quote)
    except SupplierQuoteRepositoryError as exc:
        raise _repository_http_error(exc) from exc

    changed_fields = sorted(updates)
    if lines_payload is not None:
        changed_fields.append("lines")
    await audit.append(
        event_type=AuditEventType.SUPPLIER_QUOTE_UPDATED,
        actor=principal.sub,
        entity_type="supplier_quote",
        entity_id=str(quote.id),
        payload={
            "tender_id": str(quote.tender_id) if quote.tender_id else None,
            "quote_reference": quote.quote_reference,
            "line_count": len(quote.lines),
            "changed_fields": changed_fields,
        },
    )
    return {"quote": _quote_payload(quote)}


@router.post("/{quote_id}/reject")
async def reject_supplier_quote(
    quote_id: UUID,
    payload: SupplierQuoteRejectPayload | None = None,
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Reject a supplier quote that should not be used for procurement."""

    existing = await repository.get(quote_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier quote not found")
    await _ensure_quote_access(existing, tenders, principal, "reject")
    if existing.status is SupplierQuoteStatus.REJECTED:
        return {"quote": _quote_payload(existing)}
    previous_status = existing.status.value
    reason = payload.reason if payload is not None else None
    try:
        quote = await repository.reject(quote_id, reason=reason)
    except SupplierQuoteRepositoryError as exc:
        raise _repository_http_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SUPPLIER_QUOTE_REJECTED,
        actor=principal.sub,
        entity_type="supplier_quote",
        entity_id=str(quote.id),
        payload={
            "tender_id": str(quote.tender_id) if quote.tender_id else None,
            "quote_reference": quote.quote_reference,
            "previous_status": previous_status,
            "reason": reason,
        },
    )
    return {"quote": _quote_payload(quote)}


@router.delete("/{quote_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_supplier_quote(
    quote_id: UUID,
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> Response:
    """Delete an open supplier quote and its lines."""

    existing = await repository.get(quote_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier quote not found")
    await _ensure_quote_access(existing, tenders, principal, "delete")
    try:
        await repository.delete(quote_id)
    except SupplierQuoteRepositoryError as exc:
        raise _repository_http_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SUPPLIER_QUOTE_DELETED,
        actor=principal.sub,
        entity_type="supplier_quote",
        entity_id=str(existing.id),
        payload={
            "tender_id": str(existing.tender_id) if existing.tender_id else None,
            "quote_reference": existing.quote_reference,
            "supplier_name": existing.supplier_name,
            "line_count": len(existing.lines),
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_supplier_quote(
    payload: ManualSupplierQuotePayload,
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Create a dashboard-entered supplier quote for a tender."""

    stored = await tenders.get(payload.tender_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tender not found")
    _ensure_tender_access(stored, principal)

    tender_item_ids = {item.id for item in stored.tender.items}
    unknown = sorted(
        str(line.tender_item_id) for line in payload.lines if line.tender_item_id not in tender_item_ids
    )
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="quote line references unknown tender item(s): " + ", ".join(unknown),
        )

    quote_id = uuid4()
    try:
        lines = [
            SupplierQuoteLine(
                supplier_quote_id=quote_id,
                line_number=line.line_number,
                description=line.description,
                tender_item_id=line.tender_item_id,
                quantity=line.quantity,
                unit=line.unit,
                unit_price_net=line.unit_price_net,
                moq=line.moq,
                pack_size=line.pack_size,
                delivery_days=line.delivery_days,
                notes=line.notes,
                tiers=[
                    PriceTier(
                        min_quantity=tier.min_quantity,
                        unit_price_net=tier.unit_price_net,
                    )
                    for tier in line.volume_tiers
                ],
                attributes=dict(line.attributes),
            )
            for line in payload.lines
        ]
        quote = SupplierQuote(
            id=quote_id,
            supplier_name=payload.supplier_name,
            supplier_contact_email=str(payload.supplier_contact_email)
            if payload.supplier_contact_email
            else None,
            quote_reference=payload.quote_reference,
            tender_id=payload.tender_id,
            status=SupplierQuoteStatus.RECEIVED,
            currency=stored.tender.currency,
            valid_until=payload.valid_until,
            payment_terms=payload.payment_terms,
            incoterms=payload.incoterms,
            delivery_days=payload.delivery_days,
            lines=lines,
            total_net=q2(
                sum(
                    (line.quantity * line.unit_price_net for line in lines),
                    start=Decimal("0.00"),
                )
            ),
            raw_extraction={"source": "dashboard"},
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"invalid supplier quote: {exc}",
        ) from exc

    try:
        stored_quote = await repository.save(quote)
        await session.commit()
    except SupplierQuoteRepositoryError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if not stored_quote.created:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="a quote with this supplier and reference already exists",
        )

    try:
        await audit.append(
            event_type=AuditEventType.SUPPLIER_QUOTE_INGESTED,
            actor=principal.sub,
            entity_type="supplier_quote",
            entity_id=str(stored_quote.quote_id),
            payload={
                "source": "dashboard",
                "tender_id": str(payload.tender_id),
                "quote_reference": quote.quote_reference,
                "line_count": len(lines),
            },
        )
    except AuditServiceError as exc:
        logger.warning("manual supplier quote %s saved but audit append failed: %s", quote_id, exc)

    return {"quote": _quote_payload(quote)}
