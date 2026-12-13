"""Customer-offer read endpoints with ownership-aware RBAC."""

from __future__ import annotations

import logging
import re
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_email_account_service,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_smtp_notifier,
    get_tender_repository,
    require_roles,
)
from src.api.schemas import (
    OfferSendPayload,
    OfferStatusPayload,
    OfferUpdatePayload,
)
from src.api.security import Principal, Role
from src.config import Settings
from src.generators.offer_pdf import build_offer_pdf
from src.integrations.minio_client import MinioObjectStorage
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import AuditEventType, CustomerOfferStatus, TenderStatus
from src.models.schemas import CustomerOffer, q2
from src.parsers.gaeb_parser import GaebExportError, write_x84
from src.repositories.offer_repository import (
    OfferRepository,
    OfferRepositoryConflict,
    OfferRepositoryError,
)
from src.repositories.quotation_sync_repository import QuotationSyncJobRepository
from src.repositories.tender_repository import TenderRepository, TenderRepositoryError
from src.services.approval_service import ApprovalService
from src.services.audit_service import AuditService, AuditServiceError
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailNotFoundError,
    OutboundAttachment,
)
from src.services.offer_editing import OfferEditError, OfferLineEdit, edit_draft_offer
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
    return {
        "offers": [offer.model_dump(mode="json") for offer in offers],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{offer_id}")
async def get_offer(
    offer_id: UUID,
    repository: OfferRepository = Depends(get_offer_repository),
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
    return {
        "offer": stored.offer.model_dump(mode="json"),
        "vat_breakdown": _vat_breakdown(stored.offer),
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
    root = settings.gaeb_export_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{safe[:120]}.x84"


def _existing_export(settings: Settings, offer: CustomerOffer) -> Path | None:
    if not offer.gaeb_export_path:
        return None
    root = settings.gaeb_export_dir.resolve()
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
    if offer.tender_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="offer is not linked to a tender with a GAEB source",
        )

    tender = await tenders.get(offer.tender_id)
    if tender is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source tender not found")
    try:
        hydrated = await load_tender_document(tender, storage)
    except TenderDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    if hydrated.document is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="a GAEB .x83/.d83 source document is required to export an .x84 bid",
        )

    service = ApprovalService(settings.ed25519_approval_public_key)
    if not service.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ED25519_APPROVAL_PUBLIC_KEY is not configured",
        )

    target = _export_target(settings, offer)
    try:
        write_x84(hydrated.document, offer, target, approval_service=service)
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
            vat_rate=line.vat_rate,
            unit_price_net=line.unit_price_net,
            quantity=line.quantity,
        )
        for line in payload.lines
    ]
    try:
        updated = edit_draft_offer(
            offer,
            customer_name=payload.customer_name,
            customer_contact_email=(
                str(payload.customer_contact_email) if payload.customer_contact_email else None
            ),
            valid_until=payload.valid_until,
            freight_flat_net=payload.freight_flat_net,
            pallet_unit_net=payload.pallet_unit_net,
            pallet_count=payload.pallet_count,
            lines=line_edits,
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
    repository: OfferRepository = Depends(get_offer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Generate and download the branded Angebot PDF."""

    stored = await repository.get(offer_id)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    offer = stored.offer
    _ensure_offer_access(offer, principal)
    if offer.status not in _APPROVED_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="the Angebot PDF is available for approved, sent or accepted offers",
        )
    content = build_offer_pdf(offer, settings)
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


@router.post("/{offer_id}/send")
async def send_customer_offer(
    offer_id: UUID,
    payload: OfferSendPayload | None = None,
    settings: Settings = Depends(get_app_settings),
    repository: OfferRepository = Depends(get_offer_repository),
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

    pdf = build_offer_pdf(offer, settings)
    x84_path = _existing_export(settings, offer)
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
                await smtp.send_offer(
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
