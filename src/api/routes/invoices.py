"""Invoice billing reads, payment recording and credit-note generation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_credit_note_repository,
    get_email_account_service,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    require_roles,
)
from src.api.invoices import (
    InvoiceWiringError,
    create_invoice_from_offer,
    create_standalone_invoice,
    invoice_company_status,
)
from src.api.schemas import (
    InvoiceCancelPayload,
    InvoiceCreatePayload,
    InvoiceCreditPayload,
    InvoiceDunningRunPayload,
    InvoiceEmailPayload,
    InvoicePaymentPayload,
)
from src.api.security import Principal, Role
from src.config import Settings
from src.integrations.minio_client import (
    MinioObjectStorage,
    ObjectStorageError,
    object_name_for_invoice,
)
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import AuditEventType, CustomerOfferStatus, InvoiceStatus
from src.repositories.credit_note_repository import (
    CreditNoteRepository,
    CreditNoteRepositoryError,
)
from src.repositories.invoice_repository import (
    InvoiceRepository,
    InvoiceRepositoryError,
    StoredInvoice,
)
from src.repositories.offer_repository import OfferRepository, OfferRepositoryError
from src.repositories.quotation_sync_repository import QuotationSyncJobRepository
from src.services.audit_service import AuditService, AuditServiceError
from src.services.credit_note_documents import generate_credit_note_documents
from src.services.dunning import DunningError, DunningRouter, run_dunning
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailNotFoundError,
    OutboundAttachment,
)
from src.services.quotation_sync import queue_erpnext_document

__all__ = ["router"]

router = APIRouter(prefix="/invoices", tags=["invoices"])


def _is_sales_only(principal: Principal) -> bool:
    return principal.has_any((Role.SALES,)) and not principal.has_any(
        (Role.ADMIN, Role.VIEWER, Role.APPROVER)
    )


async def _authorize(
    invoice: StoredInvoice,
    principal: Principal,
    offers: OfferRepository,
) -> None:
    if not _is_sales_only(principal):
        return
    if invoice.offer_id is None:
        if invoice.owner != principal.sub:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="sales users may only access their own invoices",
            )
        return
    offer = await offers.get(invoice.offer_id)
    if offer is None or offer.offer.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only access their own invoices",
        )


def _authorize_offer(offer: Any, principal: Principal) -> None:
    if _is_sales_only(principal) and offer.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only invoice their own offers",
        )


def _status_text(value: Any) -> str | None:
    if value is None:
        return None
    return str(getattr(value, "value", value))


def _stored_object_name(invoice: StoredInvoice, document_format: str) -> str | None:
    artifact = invoice.artifacts.get(document_format)
    if isinstance(artifact, dict):
        object_name = artifact.get("object_name")
        if isinstance(object_name, str):
            return object_name
    return None


async def _rollback_repository(repository: Any) -> None:
    rollback = getattr(repository, "rollback", None)
    if callable(rollback):
        await rollback()
        return
    session = getattr(repository, "session", None)
    session_rollback = getattr(session, "rollback", None)
    if callable(session_rollback):
        await session_rollback()


@router.get("")
async def list_invoices(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    invoice_status: InvoiceStatus | None = Query(default=None, alias="status"),
    repository: InvoiceRepository = Depends(get_invoice_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> dict[str, Any]:
    owner = principal.sub if _is_sales_only(principal) else None
    invoices = await repository.list(
        owner=owner,
        status=invoice_status,
        limit=limit,
        offset=offset,
    )
    total = await repository.count(owner=owner, status=invoice_status)
    return {
        "invoices": [invoice.as_dict() for invoice in invoices],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/seller-profile")
async def get_invoice_seller_profile(
    settings: Settings = Depends(get_app_settings),
    _: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> dict[str, Any]:
    """Return the configured invoice sender and any blocking address gaps."""

    return invoice_company_status(settings)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_invoice(
    payload: InvoiceCreatePayload,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Issue a ZUGFeRD/XRechnung invoice from an offer or explicit line items."""

    offer = None
    if payload.offer_id is not None:
        offer = await offers.get(payload.offer_id)
        if offer is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
        _authorize_offer(offer.offer, principal)
        if offer.offer.status not in {
            CustomerOfferStatus.APPROVED,
            CustomerOfferStatus.SENT,
            CustomerOfferStatus.ACCEPTED,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "an e-invoice can only be created from an approved, sent or accepted offer; "
                    f"this offer is {offer.offer.status.value}"
                ),
            )
    try:
        if offer is not None:
            stored, artifacts = await create_invoice_from_offer(
                offer.offer,
                settings,
                payload,
                storage,
                invoice_repository=repository,
                actor=principal.sub,
            )
        else:
            stored, artifacts = await create_standalone_invoice(
                payload,
                settings,
                storage,
                invoice_repository=repository,
                actor=principal.sub,
            )
    except InvoiceWiringError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    if offer is not None:
        try:
            await offers.save(
                offer.offer.model_copy(
                    update={
                        "invoice_artifacts": {
                            **dict(offer.offer.invoice_artifacts),
                            **dict(artifacts),
                        }
                    }
                )
            )
        except OfferRepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"invoice issued but offer artifact persistence failed: {exc}",
            ) from exc

    stored_buyer = getattr(stored.invoice, "buyer", None)
    buyer_name = getattr(stored_buyer, "name", None) or (
        offer.offer.customer_name if offer is not None else payload.buyer_name
    )
    try:
        await audit.append(
            event_type=AuditEventType.INVOICE_ISSUED,
            actor=principal.sub,
            entity_type="invoice",
            entity_id=str(stored.id),
            payload={
                "invoice_number": stored.invoice.invoice_number,
                "offer_id": str(offer.offer.id) if offer is not None else None,
                "offer_number": offer.offer.offer_number if offer is not None else None,
                "buyer_name": buyer_name,
                "standalone": offer is None,
                "total_gross": str(stored.invoice.total_gross),
                "artifacts": sorted(artifacts),
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"invoice issued but audit logging failed: {exc}",
        ) from exc

    erpnext_result = await queue_erpnext_document(
        sync_jobs,
        settings,
        doctype="Sales Invoice",
        reference_type="customer_invoice",
        reference_id=stored.id,
        reference=stored.invoice.invoice_number,
        offer_id=offer.offer.id if offer is not None else None,
        payload={"standalone": offer is None},
    )
    return {
        "invoice": stored.as_dict(),
        "artifacts": artifacts,
        "events": await repository.events(stored.id),
        "erpnext": erpnext_result,
    }


@router.get("/eligible-offers")
async def list_eligible_invoice_offers(
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Approved/sent/accepted offers that do not have an active invoice yet."""

    owner = principal.sub if _is_sales_only(principal) else None
    candidates: list[dict[str, Any]] = []
    for offer_status in (
        CustomerOfferStatus.APPROVED,
        CustomerOfferStatus.SENT,
        CustomerOfferStatus.ACCEPTED,
    ):
        for stored in await offers.list(limit=200, owner=owner, status=offer_status):
            invoice = await repository.get_by_offer(stored.id)
            if invoice is not None and invoice.status not in {
                InvoiceStatus.CANCELLED,
                InvoiceStatus.CREDITED,
            }:
                continue
            candidates.append(
                {
                    "id": str(stored.id),
                    "offer_number": stored.offer_number,
                    "customer_name": stored.customer_name,
                    "customer_contact_email": (
                        str(stored.customer_contact_email) if stored.customer_contact_email else None
                    ),
                    "status": stored.status.value,
                    "currency": stored.currency.value,
                    "total_net": format(stored.total_net, "f"),
                    "total_vat": format(stored.total_vat, "f"),
                    "total_gross": format(stored.total_gross, "f"),
                    "valid_until": stored.valid_until.isoformat(),
                }
            )
    return {"offers": candidates, "count": len(candidates)}


@router.post("/dunning/run")
async def run_invoice_dunning(
    payload: InvoiceDunningRunPayload,
    settings: Settings = Depends(get_app_settings),
    repository: InvoiceRepository = Depends(get_invoice_repository),
    email_service: EmailAccountService = Depends(get_email_account_service),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Trigger the dunning ladder manually (dry-run supported for previews)."""

    from datetime import date

    today = date.today()
    if not payload.dry_run:
        await repository.mark_overdue_batch(today=today)
    try:
        result = await run_dunning(
            repository,
            DunningRouter(settings, email_service=email_service, smtp=SmtpNotifier(settings)),
            first_reminder_days=settings.dunning_reminder_1_days,
            second_reminder_days=settings.dunning_reminder_2_days,
            today=today,
            dry_run=payload.dry_run,
        )
    except DunningError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    try:
        await audit.append(
            event_type=AuditEventType.INVOICE_DUNNING_RUN,
            actor=principal.sub,
            entity_type="invoice",
            entity_id="dunning",
            payload={
                "dry_run": payload.dry_run,
                "candidates": result.candidates,
                "sent_count": len(result.sent),
                "skipped": result.skipped,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"dunning check completed but audit logging failed: {exc}",
        ) from exc
    return result.as_dict()


@router.get("/{invoice_id}")
async def get_invoice(
    invoice_id: UUID,
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> dict[str, Any]:
    invoice = await repository.get_by_id(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice not found")
    await _authorize(invoice, principal, offers)
    return {
        "invoice": invoice.as_dict(),
        "events": await repository.events(invoice_id),
        "event_chain_valid": await repository.verify_event_chain(invoice_id),
    }


@router.get("/{invoice_id}/documents/{document_format}")
async def download_invoice_document(
    invoice_id: UUID,
    document_format: str,
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> Response:
    """Download the ZUGFeRD PDF or XRechnung XML for an invoice.

    The invoice only stores ``offer_id``; the offer number used in the MinIO
    object name is resolved here so the dashboard never has to chain two calls.
    """

    invoice = await repository.get_by_id(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice not found")
    await _authorize(invoice, principal, offers)

    formats = {
        "zugferd": ("pdf", "application/pdf"),
        "xrechnung": ("xml", "application/xml"),
    }
    if document_format not in formats:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="unknown document format; use zugferd or xrechnung",
        )
    extension, media_type = formats[document_format]
    offer = await offers.get(invoice.offer_id) if invoice.offer_id is not None else None
    if invoice.offer_id is not None and offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice offer not found")
    object_name = _stored_object_name(invoice, document_format)
    if object_name is None:
        if offer is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="invoice document has not been generated",
            )
        object_name = object_name_for_invoice(offer.offer.offer_number, extension)
    try:
        if not await storage.exists(object_name):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="invoice document has not been generated",
            )
        data = await storage.get_bytes(object_name)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    filename = f"{invoice.invoice.invoice_number}.{extension}"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{invoice_id}/events")
async def list_invoice_events(
    invoice_id: UUID,
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> dict[str, Any]:
    invoice = await repository.get_by_id(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice not found")
    await _authorize(invoice, principal, offers)
    return {
        "invoice_id": str(invoice_id),
        "events": await repository.events(invoice_id),
        "event_chain_valid": await repository.verify_event_chain(invoice_id),
    }


@router.post("/{invoice_id}/payments")
async def record_invoice_payment(
    invoice_id: UUID,
    payload: InvoicePaymentPayload,
    settings: Settings = Depends(get_app_settings),
    repository: InvoiceRepository = Depends(get_invoice_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    try:
        invoice = await repository.record_payment(
            invoice_id,
            payload.amount,
            actor=principal.sub,
            reference=payload.reference,
        )
    except InvoiceRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    events = await repository.events(invoice_id)
    payment_event_id: UUID | None = None
    payment_date = datetime.now(UTC).date()
    for event in reversed(events):
        if event.get("event_type") != "PAYMENT_RECORDED":
            continue
        try:
            payment_event_id = UUID(str(event.get("id")))
        except (TypeError, ValueError, AttributeError):
            payment_event_id = None
        occurred_at = event.get("occurred_at")
        if isinstance(occurred_at, str):
            try:
                parsed_payment_date = datetime.fromisoformat(occurred_at.replace("Z", "+00:00")).date()
            except ValueError:
                parsed_payment_date = None
            if parsed_payment_date is not None:
                payment_date = parsed_payment_date
        break
    erpnext_result = await queue_erpnext_document(
        sync_jobs,
        settings,
        doctype="Payment Entry",
        reference_type="customer_invoice",
        reference_id=payment_event_id or invoice_id,
        reference=invoice.invoice.invoice_number,
        offer_id=invoice.offer_id,
        payload={
            "amount": format(payload.amount, "f"),
            "reference": payload.reference,
            "invoice_id": str(invoice_id),
            "payment_date": payment_date.isoformat(),
        },
    )
    try:
        await audit.append(
            event_type=AuditEventType.INVOICE_PAYMENT_RECORDED,
            actor=principal.sub,
            entity_type="invoice",
            entity_id=str(invoice_id),
            payload={
                "invoice_number": invoice.invoice.invoice_number,
                "amount": format(payload.amount, "f"),
                "reference": payload.reference,
                "status": _status_text(getattr(invoice, "status", None)),
                "paid_amount": (
                    format(invoice.paid_amount, "f")
                    if getattr(invoice, "paid_amount", None) is not None
                    else None
                ),
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"payment recorded but audit logging failed: {exc}",
        ) from exc
    return {
        "invoice": invoice.as_dict(),
        "events": events,
        "erpnext": erpnext_result,
    }


@router.post("/{invoice_id}/cancel")
async def cancel_invoice(
    invoice_id: UUID,
    payload: InvoiceCancelPayload,
    repository: InvoiceRepository = Depends(get_invoice_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    try:
        invoice = await repository.cancel(
            invoice_id,
            actor=principal.sub,
            reason=payload.reason,
        )
    except InvoiceRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    try:
        await audit.append(
            event_type=AuditEventType.INVOICE_CANCELLED,
            actor=principal.sub,
            entity_type="invoice",
            entity_id=str(invoice_id),
            payload={
                "invoice_number": invoice.invoice.invoice_number,
                "reason": payload.reason,
                "status": _status_text(getattr(invoice, "status", None)),
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"invoice cancelled but audit logging failed: {exc}",
        ) from exc
    return {
        "invoice": invoice.as_dict(),
        "events": await repository.events(invoice_id),
    }


@router.post("/{invoice_id}/email")
async def email_invoice(
    invoice_id: UUID,
    payload: InvoiceEmailPayload,
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    settings: Settings = Depends(get_app_settings),
    email_service: EmailAccountService = Depends(get_email_account_service),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    invoice = await repository.get_by_id(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice not found")
    recipient = (
        str(payload.recipient)
        if payload.recipient is not None
        else (str(invoice.invoice.buyer.email) if invoice.invoice.buyer.email else "")
    )
    if not recipient:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="the invoice buyer has no e-mail address",
        )
    offer = await offers.get(invoice.offer_id) if invoice.offer_id is not None else None
    if invoice.offer_id is not None and offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    fallback_reference = offer.offer.offer_number if offer is not None else invoice.invoice.invoice_number
    object_names = {
        "zugferd": _stored_object_name(invoice, "zugferd")
        or object_name_for_invoice(fallback_reference, "pdf"),
        "xrechnung": _stored_object_name(invoice, "xrechnung")
        or object_name_for_invoice(fallback_reference, "xml"),
    }
    try:
        if not all([await storage.exists(name) for name in object_names.values()]):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="invoice documents have not been generated",
            )
        pdf = await storage.get_bytes(object_names["zugferd"])
        xml = await storage.get_bytes(object_names["xrechnung"])
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    channel: str | None = None
    cc_emails = tuple(str(item) for item in payload.cc_emails)
    subject = (payload.subject or "").strip() or f"Rechnung {invoice.invoice.invoice_number}"
    default_body = (
        f"Sehr geehrte Damen und Herren,\n\n"
        f"anbei erhalten Sie die Rechnung {invoice.invoice.invoice_number}.\n"
        f"Please find invoice {invoice.invoice.invoice_number} attached."
    )
    message_text = (payload.message or "").strip() or None
    body_text = message_text or default_body
    if payload.channel in {"auto", "zoho"}:
        if email_service.configured:
            try:
                account = await email_service.default_account()
                await email_service.send_message(
                    account.id,
                    to_emails=(recipient,),
                    cc_emails=cc_emails,
                    subject=subject,
                    body_text=body_text,
                    actor=principal.sub,
                    tender_id=getattr(offer.offer, "tender_id", None) if offer is not None else None,
                    attachments=(
                        OutboundAttachment(
                            filename=f"{invoice.invoice.invoice_number}.pdf",
                            content_type="application/pdf",
                            data=pdf,
                        ),
                        OutboundAttachment(
                            filename=f"{invoice.invoice.invoice_number}.xml",
                            content_type="application/xml",
                            data=xml,
                        ),
                    ),
                )
                channel = "zoho"
            except (EmailNotFoundError, EmailAccountServiceError) as exc:
                if payload.channel == "zoho":
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Zoho Mail is unavailable: {exc}",
                    ) from exc
        elif payload.channel == "zoho":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Zoho Mail is unavailable: no connected Zoho Mail account is configured",
            )

    if channel is None:
        if payload.channel == "zoho":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Zoho Mail is unavailable: no connected Zoho Mail account is configured",
            )
        notifier = SmtpNotifier(settings)
        if not notifier.configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="no connected Zoho Mail account and SMTP is not configured",
            )
        try:
            delivered = await notifier.send_invoice(
                recipient,
                invoice_number=invoice.invoice.invoice_number,
                pdf=pdf,
                xml=xml,
                buyer_name=invoice.invoice.buyer.name,
                subject=subject,
                message_text=message_text,
                cc_emails=cc_emails,
            )
        except SmtpError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"SMTP delivery failed: {exc}",
            ) from exc
        if not delivered:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="the invoice e-mail could not be delivered",
            )
        channel = "smtp"

    updated = await repository.record_email_sent(
        invoice_id,
        actor=principal.sub,
        recipient=recipient,
        artifacts=list(object_names.values()),
    )
    try:
        await audit.append(
            event_type=AuditEventType.INVOICE_EMAILED,
            actor=principal.sub,
            entity_type="invoice",
            entity_id=str(invoice_id),
            payload={
                "invoice_number": updated.invoice.invoice_number,
                "recipient": recipient,
                "channel": channel,
                "cc_emails": list(cc_emails),
                "subject": subject,
                "artifacts": list(object_names.values()),
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"invoice e-mail sent but audit logging failed: {exc}",
        ) from exc
    return {
        "invoice": updated.as_dict(),
        "events": await repository.events(invoice_id),
        "delivery": {
            "recipient": recipient,
            "channel": channel,
            "cc_emails": list(cc_emails),
            "subject": subject,
            "artifacts": list(object_names.values()),
        },
    }


@router.post("/{invoice_id}/credits")
async def generate_invoice_credit(
    invoice_id: UUID,
    payload: InvoiceCreditPayload,
    settings: Settings = Depends(get_app_settings),
    repository: CreditNoteRepository = Depends(get_credit_note_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    original_invoice = await invoices.get_by_id(invoice_id)
    try:
        credit_note = await repository.issue(
            invoice_id,
            amount=payload.amount,
            reason=payload.reason,
            issue_date=payload.issue_date,
            actor=principal.sub,
            commit=False,
        )
    except CreditNoteRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    try:
        if original_invoice is not None:
            artifacts = await generate_credit_note_documents(
                credit_note,
                original_invoice,
                storage,
                validate_schematron=True,
            )
            credit_note = await repository.attach_artifacts(credit_note.id, artifacts)
        else:
            await repository.attach_artifacts(
                credit_note.id,
                dict(getattr(credit_note, "artifacts", {}) or {}),
            )
    except Exception as exc:
        await _rollback_repository(repository)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "the credit note could not be issued because its PDF/XML documents "
                f"could not be generated: {exc}"
            ),
        ) from exc
    invoice = await invoices.get_by_id(invoice_id)
    note_payload = credit_note.as_dict()
    credit_note_number = str(
        getattr(credit_note, "credit_note_number", None) or note_payload.get("credit_note_number") or ""
    )
    credit_gross = getattr(credit_note, "total_gross", None) or note_payload.get("total_gross")
    erpnext_result = await queue_erpnext_document(
        sync_jobs,
        settings,
        doctype="Sales Invoice",
        reference_type="credit_note",
        reference_id=credit_note.id,
        reference=credit_note_number,
        offer_id=invoice.offer_id if invoice is not None else None,
        payload={
            "kind": "credit_note",
            "invoice_id": str(invoice_id),
            "invoice_number": invoice.invoice.invoice_number if invoice is not None else None,
            "amount": str(credit_gross) if credit_gross is not None else None,
        },
    )
    try:
        await audit.append(
            event_type=AuditEventType.INVOICE_CREDITED,
            actor=principal.sub,
            entity_type="invoice",
            entity_id=str(invoice_id),
            payload={
                "invoice_number": invoice.invoice.invoice_number if invoice is not None else None,
                "credit_note_id": str(credit_note.id),
                "credit_note_number": credit_note_number,
                "amount": str(credit_gross) if credit_gross is not None else None,
                "reason": payload.reason,
                "status": _status_text(getattr(invoice, "status", None)) if invoice is not None else None,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"credit note issued but audit logging failed: {exc}",
        ) from exc
    return {
        "credit_note": credit_note.as_dict(),
        "invoice": invoice.as_dict() if invoice is not None else None,
        "events": await invoices.events(invoice_id),
        "erpnext": erpnext_result,
    }


@router.get("/{invoice_id}/credit-notes")
async def list_invoice_credit_notes(
    invoice_id: UUID,
    repository: CreditNoteRepository = Depends(get_credit_note_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> dict[str, Any]:
    invoice = await invoices.get_by_id(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice not found")
    await _authorize(invoice, principal, offers)
    notes = await repository.list_for_invoice(invoice_id)
    return {
        "invoice_id": str(invoice_id),
        "credit_notes": [note.as_dict() for note in notes],
    }


@router.get("/{invoice_id}/credit-notes/{credit_note_id}/documents/{document_format}")
async def download_credit_note_document(
    invoice_id: UUID,
    credit_note_id: UUID,
    document_format: str,
    repository: CreditNoteRepository = Depends(get_credit_note_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    principal: Principal = Depends(require_roles(Role.SALES, Role.APPROVER, Role.VIEWER, Role.ADMIN)),
) -> Response:
    invoice = await invoices.get_by_id(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice not found")
    await _authorize(invoice, principal, offers)
    note = await repository.get(credit_note_id)
    if note is None or note.invoice_id != invoice_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="credit note not found")

    formats = {
        "xrechnung": ("xml", "application/xml"),
        "zugferd": ("pdf", "application/pdf"),
    }
    if document_format not in formats:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown document format")
    extension, media_type = formats[document_format]
    artifact = note.artifacts.get(document_format)
    if not isinstance(artifact, dict) or not isinstance(artifact.get("object_name"), str):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="document not found")
    object_name = artifact["object_name"]
    try:
        if not await storage.exists(object_name):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="document not found")
        data = await storage.get_bytes(object_name)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    filename = f"{note.credit_note_number}.{extension}"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
