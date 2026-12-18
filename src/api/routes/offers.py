"""Customer-offer read endpoints with ownership-aware RBAC."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_email_account_service,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_smtp_notifier,
    get_tender_repository,
    require_roles,
)
from src.api.invoices import apply_active_invoice_state
from src.api.schemas import (
    OfferCreatePayload,
    OfferRejectPayload,
    OfferRevisePayload,
    OfferSendPayload,
    OfferStatusPayload,
    OfferUpdatePayload,
)
from src.api.security import Principal, Role
from src.config import Settings
from src.generators.offer_pdf import build_offer_pdf
from src.generators.offer_xlsx import build_offer_xlsx, offer_xlsx_filename
from src.integrations.minio_client import MinioObjectStorage
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import (
    AuditEventType,
    Currency,
    CustomerOfferStatus,
    MarginMode,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, selling_price_tolerance
from src.parsers.gaeb_parser import GaebExportError, standalone_offer_document, write_x84
from src.repositories.invoice_repository import InvoiceRepository
from src.repositories.offer_repository import (
    OfferRepository,
    OfferRepositoryConflict,
    OfferRepositoryError,
)
from src.repositories.quotation_sync_repository import QuotationSyncJobRepository
from src.repositories.tender_repository import TenderRepository, TenderRepositoryError
from src.services.approval_service import ApprovalService
from src.services.audit_service import AuditService, AuditServiceError
from src.services.branding import load_pdf_logo
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailNotFoundError,
    OutboundAttachment,
)
from src.services.offer_editing import (
    OfferEditError,
    OfferLineCreate,
    OfferLineEdit,
    edit_draft_offer,
)
from src.services.pricing_service import (
    PricingError,
    apply_discount_rate,
    calculate_unit_price,
    combine_discount_rates,
)
from src.services.quotation_sync import queue_erpnext_document
from src.services.tender_documents import TenderDocumentError, load_tender_document

__all__ = ["router"]

router = APIRouter(prefix="/offers", tags=["offers"])

logger = logging.getLogger(__name__)


def _is_sales_only(principal: Principal) -> bool:
    """True for pure sales users; approvers need the global offer view."""

    return principal.has_any((Role.SALES,)) and not principal.has_any(
        (Role.ADMIN, Role.VIEWER, Role.APPROVER)
    )


def _vat_breakdown(offer: CustomerOffer) -> list[dict[str, str]]:
    """Per-rate VAT bases computed from the lines with the server rounding rules."""

    by_rate: dict[Decimal, Decimal] = {}
    for line in offer.lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    return [
        {
            "rate": str(rate),
            "taxable_amount": str(q2(base)),
            "tax_amount": str(q2(base * rate)),
        }
        for rate, base in sorted(by_rate.items())
    ]


@router.get("")
async def list_offers(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    offer_status: CustomerOfferStatus | None = Query(default=None, alias="status"),
    tender_id: UUID | None = Query(default=None),
    owner_filter: str | None = Query(default=None, alias="owner", min_length=1, max_length=128),
    repository: OfferRepository = Depends(get_offer_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN, Role.APPROVER)),
) -> dict[str, Any]:
    """List offers; pure sales users only see offers they own.

    Approvers, viewers and admins see every offer (the four-eyes rule is enforced
    on approval, not on reads). The ``owner`` filter is ignored for pure sales
    users, whose scope is always their own subject.
    """

    owner = principal.sub if _is_sales_only(principal) else owner_filter
    offers = await repository.list(
        limit=limit,
        offset=offset,
        owner=owner,
        status=offer_status,
        tender_id=tender_id,
    )
    total = await repository.count(owner=owner, status=offer_status, tender_id=tender_id)
    enriched = [apply_active_invoice_state(offer, await invoices.get_by_offer(offer.id)) for offer in offers]
    return {
        "offers": [offer.model_dump(mode="json") for offer in enriched],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


def _unique_position(base: str, used: set[str]) -> str:
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_offer(
    payload: OfferCreatePayload,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Create a standalone DRAFT offer without a preceding tender."""

    now = datetime.now(UTC)
    offer_number = (payload.offer_number or "").strip() or f"AN-{now.year}-{uuid4().hex[:8].upper()}"
    if await repository.get_by_number(offer_number) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"offer number {offer_number!r} already exists",
        )
    valid_until = payload.valid_until or (now.date() + timedelta(days=30))
    used_positions: set[str] = set()
    lines: list[CustomerOfferLine] = []
    for payload_line in payload.lines:
        position = _unique_position(payload_line.position_number.strip(), used_positions)
        line_mode = payload_line.margin_mode if payload_line.margin_mode is not None else payload.margin_mode
        line_discount = combine_discount_rates(
            payload_line.discount_rate if payload_line.discount_rate is not None else Decimal("0"),
            payload.discount_rate,
        )
        if payload_line.cost_unit_price_net is not None:
            cost = payload_line.cost_unit_price_net
            margin = payload_line.margin_rate if payload_line.margin_rate is not None else payload.margin_rate
            try:
                expected_price = apply_discount_rate(
                    calculate_unit_price(cost, margin, margin_mode=line_mode),
                    line_discount,
                )
            except PricingError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"line {position}: {exc}",
                ) from exc
            if payload_line.unit_price_net is not None:
                tolerance = selling_price_tolerance(cost, margin, line_mode, line_discount)
                if abs(payload_line.unit_price_net - expected_price) > tolerance:
                    formula = "cost/(1-margin)" if line_mode.value == "gross" else "cost*(1+margin)"
                    if line_discount:
                        formula += "*(1-discount)"
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=(
                            f"line {position}: unit_price_net {payload_line.unit_price_net} does not "
                            f"equal {formula} = {expected_price}"
                        ),
                    )
                unit_price = payload_line.unit_price_net
            else:
                unit_price = expected_price
        else:
            assert payload_line.unit_price_net is not None
            cost = payload_line.unit_price_net
            margin = Decimal("0.0000")
            line_mode = MarginMode.MARKUP
            line_discount = Decimal("0.0000")
            unit_price = payload_line.unit_price_net
        lines.append(
            CustomerOfferLine(
                position_number=position,
                description=payload_line.description,
                quantity=payload_line.quantity,
                unit=payload_line.unit,
                cost_unit_price_net=cost,
                margin_rate=margin,
                margin_mode=line_mode,
                discount_rate=line_discount,
                unit_price_net=unit_price,
                total_net=q2(payload_line.quantity * unit_price),
                vat_rate=(payload_line.vat_rate if payload_line.vat_rate is not None else payload.vat_rate),
            )
        )

    if payload.freight_flat_net > 0:
        position = _unique_position("FREIGHT", used_positions)
        amount = q2(payload.freight_flat_net)
        lines.append(
            CustomerOfferLine(
                position_number=position,
                description="Fracht / Freight",
                quantity=Decimal("1"),
                unit=UnitOfMeasure.STUECK,
                cost_unit_price_net=amount,
                margin_rate=Decimal("0.0000"),
                margin_mode=MarginMode.MARKUP,
                discount_rate=Decimal("0.0000"),
                unit_price_net=amount,
                total_net=amount,
                vat_rate=payload.vat_rate,
            )
        )
    if payload.pallet_count > 0 and payload.pallet_unit_net > 0:
        position = _unique_position("PALLET", used_positions)
        pallet_price = q2(payload.pallet_unit_net)
        lines.append(
            CustomerOfferLine(
                position_number=position,
                description="Paletten / Pallets",
                quantity=Decimal(payload.pallet_count),
                unit=UnitOfMeasure.PALETTE,
                cost_unit_price_net=pallet_price,
                margin_rate=Decimal("0.0000"),
                margin_mode=MarginMode.MARKUP,
                discount_rate=Decimal("0.0000"),
                unit_price_net=pallet_price,
                total_net=q2(Decimal(payload.pallet_count) * pallet_price),
                vat_rate=payload.vat_rate,
            )
        )

    total_net = q2(sum((offer_line.total_net for offer_line in lines), start=Decimal("0.00")))
    vat_by_rate: dict[Decimal, Decimal] = {}
    for offer_line in lines:
        vat_by_rate[offer_line.vat_rate] = (
            vat_by_rate.get(offer_line.vat_rate, Decimal("0.00")) + offer_line.total_net
        )
    total_vat = q2(sum((q2(base * rate) for rate, base in vat_by_rate.items()), start=Decimal("0.00")))
    offer = CustomerOffer(
        id=uuid4(),
        offer_number=offer_number,
        version=1,
        parent_offer_id=None,
        customer_name=payload.customer_name,
        customer_contact_email=payload.customer_contact_email,
        customer_reference=payload.customer_reference,
        status=CustomerOfferStatus.DRAFT,
        currency=Currency.EUR,
        lines=lines,
        margin_rate=payload.margin_rate,
        total_net=total_net,
        vat_rate=payload.vat_rate,
        total_vat=total_vat,
        total_gross=q2(total_net + total_vat),
        valid_until=valid_until,
        payment_terms=payload.payment_terms,
        delivery_terms=payload.delivery_terms,
        notes=payload.notes,
        owner=principal.sub,
        created_at=now,
        updated_at=now,
    )
    try:
        saved = await repository.save(offer)
    except OfferRepositoryConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OfferRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    await audit.append(
        event_type=AuditEventType.OFFER_CREATED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(saved.offer.id),
        payload={
            "offer_number": saved.offer.offer_number,
            "customer_name": saved.offer.customer_name,
            "total_net": str(saved.offer.total_net),
            "total_gross": str(saved.offer.total_gross),
            "lines": len(saved.offer.lines),
            "standalone": True,
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(saved.offer),
    }


@router.get("/{offer_id}")
async def get_offer(
    offer_id: UUID,
    repository: OfferRepository = Depends(get_offer_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN, Role.APPROVER)),
) -> dict[str, Any]:
    """Read one offer; pure sales users may only read their own offers.

    The response adds a server-computed ``vat_breakdown`` so the dashboard never
    re-derives financial values from raw strings.
    """

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    if _is_sales_only(principal) and stored.offer.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only read their own offers",
        )
    offer = apply_active_invoice_state(stored.offer, await invoices.get_by_offer(offer_id))
    return {
        "offer": offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(offer),
    }


_APPROVED_STATUSES: frozenset[CustomerOfferStatus] = frozenset(
    {
        CustomerOfferStatus.APPROVED,
        CustomerOfferStatus.SENT,
        CustomerOfferStatus.ACCEPTED,
    }
)


def _ensure_offer_access(offer: CustomerOffer, principal: Principal) -> None:
    if _is_sales_only(principal) and offer.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only export their own offers",
        )


def _export_target(settings: Settings, offer: CustomerOffer) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", offer.offer_number).strip("-") or "offer"
    root = Path(settings.gaeb_export_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{safe[:120]}.x84"


def _existing_export(settings: Settings, offer: CustomerOffer) -> Path | None:
    if not offer.gaeb_export_path:
        return None
    root = Path(settings.gaeb_export_dir).resolve()
    candidate = Path(offer.gaeb_export_path)
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    return resolved


def _x84_response(path: Path) -> Response:
    return Response(
        content=path.read_bytes(),
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="{path.name}"'},
    )


@router.get("/{offer_id}/x84")
async def download_x84_bid(
    offer_id: UUID,
    settings: Settings = Depends(get_app_settings),
    repository: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Download an already-exported GAEB ``.x84`` bid for an approved offer."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    _ensure_offer_access(stored.offer, principal)
    path = _existing_export(settings, stored.offer)
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="GAEB bid has not been exported for this offer",
        )
    return _x84_response(path)


@router.post("/{offer_id}/x84")
async def export_x84_bid(
    offer_id: UUID,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: OfferRepository = Depends(get_offer_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Generate (or reuse) the approved offer's GAEB ``.x84`` bid and download it."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)

    existing = _existing_export(settings, offer)
    if existing is not None:
        return _x84_response(existing)

    if offer.status not in _APPROVED_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="only an approved offer can be exported as a GAEB bid",
        )

    gaeb_document = None
    source_tender = None
    if offer.tender_id is not None:
        source_tender = await tenders.get(offer.tender_id)
        if source_tender is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source tender not found")
        try:
            hydrated = await load_tender_document(source_tender, storage)
        except TenderDocumentError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        gaeb_document = hydrated.document
        if gaeb_document is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="a GAEB .x83/.d83 source document is required to export an .x84 bid",
            )
    else:
        try:
            gaeb_document = standalone_offer_document(offer)
        except GaebExportError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"GAEB X84 export failed: {exc}",
            ) from exc

    service = ApprovalService(settings.ed25519_approval_public_key)
    if not service.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ED25519_APPROVAL_PUBLIC_KEY is not configured",
        )

    target = _export_target(settings, offer)
    try:
        write_x84(
            gaeb_document,
            offer,
            target,
            approval_service=service,
            tender=source_tender.tender if source_tender is not None else None,
        )
    except GaebExportError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"GAEB X84 export failed: {exc}",
        ) from exc

    updated = offer.model_copy(update={"gaeb_export_path": str(target)})
    try:
        await repository.save(updated)
    except OfferRepositoryConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OfferRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"GAEB exported but offer metadata could not be saved: {exc}",
        ) from exc

    try:
        await audit.append(
            event_type=AuditEventType.GAEB_EXPORTED,
            actor=principal.sub,
            entity_type="customer_offer",
            entity_id=str(offer.id),
            payload={
                "offer_number": offer.offer_number,
                "path": str(target),
                "filename": target.name,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"GAEB exported but audit logging failed: {exc}",
        ) from exc

    return _x84_response(target)


@router.patch("/{offer_id}")
async def update_draft_offer(
    offer_id: UUID,
    payload: OfferUpdatePayload,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Edit a DRAFT offer; totals are recalculated by the deterministic engine."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status is not CustomerOfferStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"only DRAFT offers can be edited; this offer is {offer.status.value}",
        )
    line_edits = [
        OfferLineEdit(
            line_id=line.line_id,
            position_number=line.position_number,
            margin_rate=line.margin_rate,
            margin_mode=line.margin_mode,
            discount_rate=line.discount_rate,
            vat_rate=line.vat_rate,
            unit_price_net=line.unit_price_net,
            quantity=line.quantity,
        )
        for line in payload.lines
    ]
    line_creates = [
        OfferLineCreate(
            position_number=line.position_number,
            description=line.description,
            quantity=line.quantity,
            unit=line.unit,
            cost_unit_price_net=line.cost_unit_price_net,
            margin_rate=line.margin_rate,
            margin_mode=line.margin_mode,
            discount_rate=line.discount_rate,
            vat_rate=line.vat_rate,
            unit_price_net=line.unit_price_net,
        )
        for line in payload.add_lines
    ]
    email = (
        (str(payload.customer_contact_email) if payload.customer_contact_email else None)
        if "customer_contact_email" in payload.model_fields_set
        else offer.customer_contact_email
    )
    try:
        updated = edit_draft_offer(
            offer,
            customer_name=payload.customer_name,
            customer_contact_email=email,
            valid_until=payload.valid_until,
            freight_flat_net=payload.freight_flat_net,
            pallet_unit_net=payload.pallet_unit_net,
            pallet_count=payload.pallet_count,
            lines=line_edits,
            add_lines=line_creates,
            remove_line_ids=payload.remove_line_ids,
            remove_positions=payload.remove_positions,
        )
    except (OfferEditError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    try:
        saved = await repository.save(updated)
    except OfferRepositoryConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OfferRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    await audit.append(
        event_type=AuditEventType.OFFER_UPDATED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={
            "offer_number": saved.offer.offer_number,
            "total_net_before": str(offer.total_net),
            "total_net_after": str(saved.offer.total_net),
            "total_gross_after": str(saved.offer.total_gross),
            "lines": len(saved.offer.lines),
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(saved.offer),
    }


@router.delete("/{offer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_draft_offer(
    offer_id: UUID,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> Response:
    """Delete a DRAFT offer only when it has no approval/invoice artifacts."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status is not CustomerOfferStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"only DRAFT offers can be deleted; this offer is {offer.status.value}",
        )
    artifacts = bool(
        offer.ed25519_approval_signature
        or offer.approval_payload_hash
        or offer.gaeb_export_path
        or offer.invoice_artifacts
        or offer.erpnext_quotation_name
    )
    if artifacts or await repository.has_linked_invoices(offer_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="offer has approval, ERP or invoice artifacts and cannot be deleted",
        )
    try:
        await audit.append(
            event_type=AuditEventType.OFFER_DELETED,
            actor=principal.sub,
            entity_type="customer_offer",
            entity_id=str(offer_id),
            payload={
                "offer_number": offer.offer_number,
                "total_net": str(offer.total_net),
                "total_gross": str(offer.total_gross),
                "owner": offer.owner,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"offer not deleted because audit logging failed: {exc}",
        ) from exc
    try:
        await repository.delete(offer_id)
    except OfferRepositoryError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{offer_id}/pdf")
async def download_offer_pdf(
    offer_id: UUID,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Generate and download the branded Angebot PDF (DRAFT preview included)."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    content = build_offer_pdf(offer, settings, logo=await load_pdf_logo(storage))
    filename = re.sub(r"[^A-Za-z0-9._-]+", "-", f"Angebot-{offer.offer_number}").strip("-")
    await audit.append(
        event_type=AuditEventType.OFFER_PDF_GENERATED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={"offer_number": offer.offer_number, "filename": f"{filename}.pdf"},
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}.pdf"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/{offer_id}/xlsx")
async def download_offer_xlsx(
    offer_id: UUID,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Export the offer as a structured LV / Leistungsverzeichnis Excel workbook."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    content = build_offer_xlsx(offer)
    filename = offer_xlsx_filename(offer)
    await audit.append(
        event_type=AuditEventType.OFFER_XLSX_GENERATED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={"offer_number": offer.offer_number, "filename": filename},
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/{offer_id}/revise")
async def revise_offer(
    offer_id: UUID,
    payload: OfferRevisePayload | None = None,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Clone an existing offer into a new editable DRAFT version."""

    body = payload or OfferRevisePayload()
    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    parent = stored.offer
    _ensure_offer_access(parent, principal)
    now = datetime.now(UTC)
    new_version = parent.version + 1
    requested_number = (body.offer_number or "").strip()
    if requested_number:
        new_number = requested_number[:128]
        if await repository.get_by_number(new_number) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"offer number {new_number!r} already exists",
            )
    else:
        suffix = f"-V{new_version}"
        base_parent = re.sub(r"-V\d+$", "", parent.offer_number, flags=re.IGNORECASE) or parent.offer_number
        base_number = base_parent[: max(1, 128 - len(suffix))]
        new_number = f"{base_number}{suffix}"
        while await repository.get_by_number(new_number) is not None:
            suffix = f"-V{new_version}-{uuid4().hex[:4].upper()}"
            base_number = base_parent[: max(1, 128 - len(suffix))]
            new_number = f"{base_number}{suffix}"
    copied_lines = [line.model_copy(update={"id": uuid4(), "offer_id": None}) for line in parent.lines]
    revised = parent.model_copy(
        update={
            "id": uuid4(),
            "offer_number": new_number,
            "version": new_version,
            "parent_offer_id": parent.id,
            "status": CustomerOfferStatus.DRAFT,
            "lines": copied_lines,
            "valid_until": body.valid_until or parent.valid_until,
            "ed25519_approval_signature": None,
            "approval_payload_hash": None,
            "approved_by": None,
            "approved_at": None,
            "self_approved": False,
            "rejection_reason": None,
            "rejected_by": None,
            "rejected_at": None,
            "owner": principal.sub,
            "erpnext_quotation_name": None,
            "invoice_artifacts": {},
            "gaeb_export_path": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    try:
        saved = await repository.save(revised)
    except OfferRepositoryConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OfferRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    await audit.append(
        event_type=AuditEventType.OFFER_REVISED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(saved.offer.id),
        payload={
            "offer_number": saved.offer.offer_number,
            "parent_offer_id": str(parent.id),
            "parent_offer_number": parent.offer_number,
            "version": new_version,
            "total_net": str(saved.offer.total_net),
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(saved.offer),
    }


@router.post("/{offer_id}/submit")
async def submit_offer_for_approval(
    offer_id: UUID,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Submit a DRAFT offer to the approval queue (DRAFT -> PENDING_APPROVAL)."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status is not CustomerOfferStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"only DRAFT offers can be submitted for approval; this offer is {offer.status.value}",
        )
    now = datetime.now(UTC)
    updated = offer.model_copy(
        update={
            "status": CustomerOfferStatus.PENDING_APPROVAL,
            "rejection_reason": None,
            "rejected_by": None,
            "rejected_at": None,
            "updated_at": now,
        }
    )
    try:
        saved = await repository.save(updated)
    except OfferRepositoryConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OfferRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    await audit.append(
        event_type=AuditEventType.OFFER_SUBMITTED_FOR_APPROVAL,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={
            "offer_number": offer.offer_number,
            "from_status": offer.status.value,
            "to_status": CustomerOfferStatus.PENDING_APPROVAL.value,
            "total_net": str(saved.offer.total_net),
            "total_gross": str(saved.offer.total_gross),
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(saved.offer),
    }


@router.post("/{offer_id}/reject")
async def reject_pending_offer(
    offer_id: UUID,
    payload: OfferRejectPayload,
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN, Role.APPROVER)),
) -> dict[str, Any]:
    """Reject a PENDING_APPROVAL offer back to DRAFT or REJECTED with a reason."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status is not CustomerOfferStatus.PENDING_APPROVAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "only PENDING_APPROVAL offers can be rejected or returned to draft; "
                f"this offer is {offer.status.value}"
            ),
        )
    target = CustomerOfferStatus.DRAFT if payload.return_to_draft else CustomerOfferStatus.REJECTED
    now = datetime.now(UTC)
    updated = offer.model_copy(
        update={
            "status": target,
            "ed25519_approval_signature": None,
            "approval_payload_hash": None,
            "approved_by": None,
            "approved_at": None,
            "self_approved": False,
            "rejection_reason": payload.reason.strip(),
            "rejected_by": principal.sub[:128],
            "rejected_at": now,
            "updated_at": now,
        }
    )
    try:
        saved = await repository.save(updated)
    except OfferRepositoryConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OfferRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    await audit.append(
        event_type=AuditEventType.OFFER_REJECTED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={
            "offer_number": offer.offer_number,
            "from_status": offer.status.value,
            "to_status": target.value,
            "reason": payload.reason.strip(),
            "return_to_draft": payload.return_to_draft,
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(saved.offer),
    }


@router.post("/{offer_id}/send")
async def send_customer_offer(
    offer_id: UUID,
    payload: OfferSendPayload | None = None,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: OfferRepository = Depends(get_offer_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    email_service: EmailAccountService = Depends(get_email_account_service),
    smtp: SmtpNotifier = Depends(get_smtp_notifier),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Send an approved Angebot (PDF plus optional .x84) or record a portal submission."""

    body = payload or OfferSendPayload()
    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status is not CustomerOfferStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="only an APPROVED offer can be sent",
        )

    recipient = (
        str(body.to_email)
        if body.to_email
        else (str(offer.customer_contact_email) if offer.customer_contact_email else None)
    )
    if body.transport == "email" and not recipient:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="the customer e-mail address is missing",
        )

    x84_path = _existing_export(settings, offer)
    if x84_path is None and offer.tender_id is not None:
        tender = await tenders.get(offer.tender_id)
        if tender is not None:
            try:
                hydrated = await load_tender_document(tender, storage)
            except TenderDocumentError as exc:
                logger.warning("auto .x84 export skipped for %s: %s", offer.offer_number, exc)
                hydrated = None
            if hydrated is not None and hydrated.document is not None:
                approval_service = ApprovalService(settings.ed25519_approval_public_key)
                if approval_service.configured:
                    target = _export_target(settings, offer)
                    try:
                        write_x84(
                            hydrated.document,
                            offer,
                            target,
                            approval_service=approval_service,
                            tender=tender.tender,
                        )
                    except GaebExportError as exc:
                        logger.warning("auto .x84 export failed for %s: %s", offer.offer_number, exc)
                    else:
                        x84_path = target
                        offer = offer.model_copy(update={"gaeb_export_path": str(target)})
                        try:
                            await audit.append(
                                event_type=AuditEventType.GAEB_EXPORTED,
                                actor=principal.sub,
                                entity_type="customer_offer",
                                entity_id=str(offer_id),
                                payload={
                                    "offer_number": offer.offer_number,
                                    "path": str(target),
                                    "filename": target.name,
                                    "automatic": True,
                                },
                            )
                        except AuditServiceError as exc:
                            logger.warning("auto .x84 audit failed: %s", exc)
    pdf = build_offer_pdf(offer, settings, logo=await load_pdf_logo(storage))
    x84_bytes = x84_path.read_bytes() if x84_path is not None else None
    subject = body.subject or f"Angebot {offer.offer_number} / Quotation {offer.offer_number}"
    transport = body.transport
    channel: str | None = None
    if body.transport == "email":
        if recipient is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="the customer e-mail address is missing",
            )
        attachments: tuple[OutboundAttachment, ...] = (
            OutboundAttachment(
                filename=f"Angebot-{offer.offer_number}.pdf",
                content_type="application/pdf",
                data=pdf,
            ),
        )
        if x84_bytes is not None and x84_path is not None:
            attachments = (
                *attachments,
                OutboundAttachment(
                    filename=x84_path.name,
                    content_type="application/xml",
                    data=x84_bytes,
                ),
            )
        sent = False
        if body.channel in {"auto", "zoho"}:
            try:
                account = await email_service.default_account()
                await email_service.send_message(
                    account.id,
                    to_emails=(recipient,),
                    cc_emails=tuple(str(item) for item in body.cc_emails),
                    subject=subject,
                    body_text=(body.message or "").strip()
                    or f"Anbei erhalten Sie unser Angebot {offer.offer_number}.\n"
                    "Please find our quotation attached.",
                    actor=principal.sub,
                    tender_id=offer.tender_id,
                    attachments=attachments,
                )
                channel = "zoho"
                sent = True
            except (EmailNotFoundError, EmailAccountServiceError) as exc:
                if body.channel == "zoho":
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Zoho Mail is unavailable: {exc}",
                    ) from exc
        if not sent:
            if not smtp.configured:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="no connected Zoho Mail account and SMTP is not configured",
                )
            try:
                delivered = await smtp.send_offer(
                    recipient,
                    offer_number=offer.offer_number,
                    customer_name=offer.customer_name,
                    pdf=pdf,
                    subject=subject,
                    message_text=body.message,
                    cc_emails=tuple(str(item) for item in body.cc_emails),
                    x84=x84_bytes,
                    x84_filename=x84_path.name if x84_path is not None else None,
                )
            except SmtpError as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"SMTP delivery failed: {exc}",
                ) from exc
            if not delivered:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="the offer e-mail could not be delivered",
                )
            channel = "smtp"
    else:
        channel = "external"

    try:
        saved = await repository.save(offer.model_copy(update={"status": CustomerOfferStatus.SENT}))
    except OfferRepositoryError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await audit.append(
        event_type=AuditEventType.OFFER_SENT,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={
            "offer_number": offer.offer_number,
            "transport": transport,
            "channel": channel,
            "recipient": recipient,
            "attachments": ["Angebot PDF"] + (["GAEB .x84"] if x84_bytes is not None else []),
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "transport": transport,
        "channel": channel,
        "recipient": recipient,
    }


@router.post("/{offer_id}/status")
async def change_offer_status(
    offer_id: UUID,
    payload: OfferStatusPayload,
    settings: Settings = Depends(get_app_settings),
    repository: OfferRepository = Depends(get_offer_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Mark an approved/sent offer Won (ACCEPTED), Lost (REJECTED) or EXPIRED."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status not in {CustomerOfferStatus.APPROVED, CustomerOfferStatus.SENT}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"cannot change a {offer.status.value} offer to {payload.status}",
        )
    target = CustomerOfferStatus(payload.status)
    try:
        saved = await repository.save(offer.model_copy(update={"status": target}))
    except OfferRepositoryError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    tender_status: str | None = None
    if target is CustomerOfferStatus.ACCEPTED and offer.tender_id is not None:
        tender = await tenders.get(offer.tender_id)
        if tender is not None and tender.tender.status is not TenderStatus.AWARDED:
            try:
                if await tenders.set_status(offer.tender_id, TenderStatus.AWARDED):
                    tender_status = TenderStatus.AWARDED.value
            except TenderRepositoryError as exc:
                # The offer decision remains authoritative; surface the failure in logs.
                logger.warning(
                    "offer %s accepted but tender %s could not be awarded: %s",
                    offer.offer_number,
                    offer.tender_id,
                    exc,
                )

    erpnext_result: dict[str, Any] | None = None
    if target is CustomerOfferStatus.ACCEPTED:
        erpnext_result = await queue_erpnext_document(
            sync_jobs,
            settings,
            doctype="Sales Order",
            reference_type="customer_offer",
            reference_id=saved.offer.id,
            reference=saved.offer.offer_number,
            offer_id=saved.offer.id,
        )

    await audit.append(
        event_type=AuditEventType.OFFER_STATUS_CHANGED,
        actor=principal.sub,
        entity_type="customer_offer",
        entity_id=str(offer_id),
        payload={
            "offer_number": offer.offer_number,
            "from_status": offer.status.value,
            "to_status": target.value,
            "note": payload.note,
            "tender_status": tender_status,
            "erpnext_status": erpnext_result["status"] if erpnext_result else None,
        },
    )
    return {
        "offer": saved.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(saved.offer),
        "tender_status": tender_status,
        "erpnext": erpnext_result,
    }
