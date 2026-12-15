"""Ed25519 approval verification, application and invoice artifacts."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import ValidationError

from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_erpnext_client,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_tender_repository,
    require_roles,
)
from src.api.invoices import (
    InvoiceWiringError,
    apply_active_invoice_state,
    generate_invoice_artifacts,
)
from src.api.schemas import ApprovalPayload, VerifyPayload, parse_customer_offer
from src.api.security import Principal, Role
from src.config import Settings
from src.integrations.erpnext_client import ERPNextClient
from src.integrations.minio_client import (
    MinioObjectStorage,
    ObjectStorageError,
    object_name_for_invoice,
)
from src.models.enums import AuditEventType, CustomerOfferStatus
from src.models.schemas import CustomerOffer
from src.repositories.invoice_repository import InvoiceRepository
from src.repositories.offer_repository import (
    OfferRepository,
    OfferRepositoryConflict,
    OfferRepositoryError,
    StoredOffer,
)
from src.repositories.quotation_sync_repository import QuotationSyncJobRepository
from src.repositories.tender_repository import TenderRepository
from src.services.approval_service import (
    ApprovalError,
    ApprovalService,
    approval_payload,
)
from src.services.audit_service import AuditService, AuditServiceError
from src.services.quotation_sync import queue_erpnext_document

__all__ = ["router"]

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _service(settings: Settings) -> ApprovalService:
    private_key = settings.ed25519_approval_private_key
    service = ApprovalService(
        settings.ed25519_approval_public_key,
        private_key.get_secret_value() if private_key is not None else None,
    )
    if not service.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ED25519_APPROVAL_PUBLIC_KEY is not configured",
        )
    return service


def _signing_service(settings: Settings) -> ApprovalService:
    """Return the service that signs approvals with the server-held key."""

    service = _service(settings)
    if not service.can_sign:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ED25519_APPROVAL_PRIVATE_KEY is not configured; the server cannot sign approvals",
        )
    return service


def _assert_four_eyes(
    principal: Principal,
    offered_approver: str | None,
    *,
    owner: str | None,
    allow_self_approval: bool = False,
) -> bool:
    """Reject owner self-approval unless the solo-operator mode is enabled.

    Returns ``True`` when the authenticated principal is the offer owner and the
    explicit ``allow_self_approval`` opt-in permitted the signature.
    """

    if not owner:
        return False
    owner_key = owner.strip().casefold()
    principal_key = principal.sub.strip().casefold()
    if principal_key == owner_key:
        if allow_self_approval:
            return True
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="four-eyes principle: the offer owner cannot approve their own offer",
        )
    approver_key = (offered_approver or "").strip().casefold()
    if approver_key and approver_key == owner_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="four-eyes principle: the approver must differ from the offer owner",
        )
    return False


def _sign(
    service: ApprovalService,
    offer: CustomerOffer,
    principal: Principal,
    approved_at: datetime | None,
) -> CustomerOffer:
    """Sign on behalf of the authenticated approver, mapping key errors to 422."""

    try:
        return service.sign(offer, approver=principal.sub, approved_at=approved_at)
    except ApprovalError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def _replayed_approval(
    service: ApprovalService,
    *,
    current: CustomerOffer,
    candidate: CustomerOffer,
) -> CustomerOffer:
    """Return the stored approval when the same offer is submitted again.

    Re-signing would mint a new signature (and therefore a new payload hash) for
    an already-approved offer, so an identical replay short-circuits to the
    stored, verified state. Any content change under the same offer number is a
    conflict instead of a silent overwrite.
    """

    if current.approved_by is None or current.approved_at is None or not service.verify(current):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="stored approval signature is invalid; refusing to replay it",
        )
    try:
        stored_payload = approval_payload(
            current,
            approver=current.approved_by,
            approved_at=current.approved_at,
        )
        candidate_payload = approval_payload(
            candidate,
            approver=current.approved_by,
            approved_at=current.approved_at,
        )
    except ApprovalError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    if stored_payload != candidate_payload:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("offer_number is already approved with a different payload (stale offer or price drift)"),
        )
    return current


def _comparison_payload(offer: CustomerOffer) -> dict[str, Any]:
    """Canonical commercial content used to detect stale approval submissions."""

    comparable = offer.model_copy(update={"self_approved": False})
    try:
        return approval_payload(
            comparable,
            approver="__comparison__",
            approved_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
    except ApprovalError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/verify")
async def verify_approval(
    payload: VerifyPayload,
    settings: Settings = Depends(get_app_settings),
    _: Principal = Depends(require_roles(Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Verify a signed offer without mutating it."""

    try:
        offer = parse_customer_offer(payload.offer)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    valid = _service(settings).verify(offer)
    return {
        "offer_number": offer.offer_number,
        "valid": valid,
        "approved_by": offer.approved_by,
    }


@router.get("/policy")
async def approval_policy(
    settings: Settings = Depends(get_app_settings),
    _: Principal = Depends(require_roles(Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Expose the active four-eyes/solo-operator policy to the approval console."""

    return {
        "allow_self_approval": settings.allow_self_approval,
        "approval_signature_required": settings.approval_signature_required,
        "signing_configured": _service(settings).can_sign,
    }


@router.post("/approve")
async def approve_offer_endpoint(
    payload: ApprovalPayload,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    erpnext: ERPNextClient = Depends(get_erpnext_client),
    repository: OfferRepository = Depends(get_offer_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Sign, persist and complete an approval idempotently by offer number.

    The Ed25519 signature is produced by the server with the custody key for the
    authenticated ``approver``; clients never submit signatures. A repeated
    submission of an already-signed offer returns the stored approval unchanged.
    """

    try:
        submitted = parse_customer_offer(payload.offer)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    service = _signing_service(settings)

    existing = await repository.get_by_number(submitted.offer_number)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="offer not found; only a persisted draft can be approved",
        )
    current = existing.offer
    if current.id != submitted.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="offer_number is already persisted with a different offer id",
        )
    if current.status in {CustomerOfferStatus.REJECTED, CustomerOfferStatus.EXPIRED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"a {current.status.value} offer cannot be approved",
        )

    tender_owner: str | None = None
    tender_id = current.tender_id or submitted.tender_id
    if tender_id is not None:
        tender = await tenders.get(tender_id)
        if tender is not None:
            tender_owner = tender.tender.owner
    effective_owner = current.owner or payload.owner or submitted.owner or tender_owner
    self_approved = _assert_four_eyes(
        principal,
        principal.sub,
        owner=effective_owner,
        allow_self_approval=settings.allow_self_approval,
    )
    already_approved = bool(current.ed25519_approval_signature)

    if current.ed25519_approval_signature:
        if current.status not in {
            CustomerOfferStatus.APPROVED,
            CustomerOfferStatus.SENT,
            CustomerOfferStatus.ACCEPTED,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot approve a {current.status.value} offer",
            )
        approved = _replayed_approval(
            service,
            current=current,
            candidate=submitted.model_copy(
                update={
                    "owner": current.owner,
                    "self_approved": current.self_approved,
                }
            ),
        )
    else:
        if current.status not in {
            CustomerOfferStatus.DRAFT,
            CustomerOfferStatus.PENDING_APPROVAL,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "only a persisted DRAFT or PENDING_APPROVAL offer can be approved; "
                    f"this offer is {current.status.value}"
                ),
            )
        if _comparison_payload(submitted) != _comparison_payload(current):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=("submitted offer is stale or has price drift relative to the persisted draft"),
            )
        updates: dict[str, Any] = {}
        if current.owner is None and effective_owner is not None:
            updates["owner"] = effective_owner
        if self_approved:
            updates["self_approved"] = True
        base = current.model_copy(update=updates) if updates else current
        approved = _sign(service, base, principal, payload.approved_at)

    # Persist the cryptographically approved state before external side effects,
    # so a failed invoice/ERP call can be retried by submitting the same offer.
    async def _persist(value: CustomerOffer) -> StoredOffer:
        try:
            return await repository.save(value)
        except OfferRepositoryConflict as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except OfferRepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"offer persistence failed: {exc}",
            ) from exc

    stored = await _persist(approved)

    persisted = stored.offer
    artifacts: dict[str, Any] | None = dict(persisted.invoice_artifacts) or None
    if payload.invoice is not None and not persisted.invoice_artifacts:
        try:
            artifacts = await generate_invoice_artifacts(
                persisted,
                settings,
                payload.invoice,
                storage,
                invoice_repository=invoices,
                actor=principal.sub,
            )
        except (InvoiceWiringError, ObjectStorageError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"offer approved and persisted, but e-invoice generation failed: {exc}",
            ) from exc
        persisted = persisted.model_copy(update={"invoice_artifacts": artifacts})
        persisted = (await _persist(persisted)).offer
        artifacts = dict(persisted.invoice_artifacts)

    if persisted.erpnext_quotation_name:
        erpnext_result: dict[str, Any] = {
            "status": "existing",
            "quotation_name": persisted.erpnext_quotation_name,
            "created": False,
        }
    elif erpnext.configured:
        # The external call is deliberately not made in the request path. A
        # durable outbox row is committed with the approval, and the worker
        # retries ERPNext with exponential backoff independently of the client.
        job, queued = await sync_jobs.enqueue(
            persisted.id,
            offer_number=persisted.offer_number,
            max_attempts=settings.quotation_sync_max_attempts,
        )
        erpnext_result = {
            "status": "queued",
            "job_id": str(job.id),
            "created": queued,
            "offer_number": persisted.offer_number,
        }
    else:
        erpnext_result = {
            "status": "skipped",
            "reason": "ERPNext API credentials are not configured",
        }

    invoice_sync: dict[str, Any] | None = None
    stored_invoice = None
    if persisted.invoice_artifacts:
        stored_invoice = await invoices.get_by_offer(persisted.id)
        if stored_invoice is not None:
            invoice_sync = await queue_erpnext_document(
                sync_jobs,
                settings,
                doctype="Sales Invoice",
                reference_type="customer_invoice",
                reference_id=stored_invoice.id,
                reference=stored_invoice.invoice.invoice_number,
                offer_id=persisted.id,
            )
    persisted = apply_active_invoice_state(persisted, stored_invoice)

    try:
        await audit.append(
            event_type=AuditEventType.OFFER_APPROVED,
            actor=principal.sub,
            entity_type="customer_offer",
            entity_id=str(persisted.id),
            payload={
                "offer_number": persisted.offer_number,
                "approver": persisted.approved_by,
                "owner": persisted.owner,
                "self_approved": persisted.self_approved,
                "invoice_artifacts": sorted(artifacts) if artifacts else [],
                "erpnext_status": erpnext_result["status"],
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"offer approved and persisted, but audit logging failed: {exc}",
        ) from exc

    return {
        "offer": persisted.model_dump(mode="json"),
        "artifacts": artifacts,
        "erpnext": erpnext_result,
        "erpnext_invoice": invoice_sync,
        "created": stored.created or not already_approved,
    }


@router.get("/{offer_number}/documents/{document_format}")
async def download_invoice_document(
    offer_number: str,
    document_format: str,
    storage: MinioObjectStorage = Depends(get_object_storage),
    _: Principal = Depends(require_roles(Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Download the generated XRechnung XML or ZUGFeRD PDF for an offer."""

    formats = {
        "xrechnung": ("xml", "application/xml"),
        "zugferd": ("pdf", "application/pdf"),
    }
    if document_format not in formats:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown document format")
    extension, media_type = formats[document_format]
    object_name = object_name_for_invoice(offer_number, extension)

    try:
        if not await storage.exists(object_name):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="document not found")
        data = await storage.get_bytes(object_name)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    filename = f"{Path(object_name).parent.name}.{extension}"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
