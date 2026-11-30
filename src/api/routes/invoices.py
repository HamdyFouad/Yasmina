"""Invoice billing reads, payment recording and credit-note generation."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from src.api.deps import (
    get_app_settings,
    get_credit_note_repository,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    require_roles,
)
from src.api.invoices import invoice_company_status
from src.api.schemas import (
    InvoiceCancelPayload,
    InvoiceCreditPayload,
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
from src.integrations.smtp_notifier import SmtpNotifier
from src.models.enums import InvoiceStatus
from src.repositories.credit_note_repository import (
    CreditNoteRepository,
    CreditNoteRepositoryError,
)
from src.repositories.invoice_repository import (
    InvoiceRepository,
    InvoiceRepositoryError,
    StoredInvoice,
)
from src.repositories.offer_repository import OfferRepository
from src.services.credit_note_documents import generate_credit_note_documents

__all__ = ["router"]

router = APIRouter(prefix="/invoices", tags=["invoices"])


def _is_sales_only(principal: Principal) -> bool:
    return principal.has_any((Role.SALES,)) and not principal.has_any((Role.ADMIN, Role.VIEWER))


async def _authorize(
    invoice: StoredInvoice,
    principal: Principal,
    offers: OfferRepository,
) -> None:
    if not _is_sales_only(principal):
        return
    offer = await offers.get(invoice.offer_id)
    if offer is None or offer.offer.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only access their own invoices",
        )


@router.get("")
async def list_invoices(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    invoice_status: InvoiceStatus | None = Query(default=None, alias="status"),
    repository: InvoiceRepository = Depends(get_invoice_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN)),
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


@router.get("/{invoice_id}")
async def get_invoice(
    invoice_id: UUID,
    repository: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN)),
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
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN)),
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
    offer = await offers.get(invoice.offer_id)
    if offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invoice offer not found")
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
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN)),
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
    repository: InvoiceRepository = Depends(get_invoice_repository),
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
    return {
        "invoice": invoice.as_dict(),
        "events": await repository.events(invoice_id),
    }


@router.post("/{invoice_id}/cancel")
async def cancel_invoice(
    invoice_id: UUID,
    payload: InvoiceCancelPayload,
    repository: InvoiceRepository = Depends(get_invoice_repository),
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
    offer = await offers.get(invoice.offer_id)
    if offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="offer not found")
    object_names = {
        "zugferd": object_name_for_invoice(offer.offer.offer_number, "pdf"),
        "xrechnung": object_name_for_invoice(offer.offer.offer_number, "xml"),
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

    notifier = SmtpNotifier(settings)
    if not notifier.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SMTP is not configured",
        )
    delivered = await notifier.send_invoice(
        recipient,
        invoice_number=invoice.invoice.invoice_number,
        pdf=pdf,
        xml=xml,
        buyer_name=invoice.invoice.buyer.name,
    )
    if not delivered:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="the invoice e-mail could not be delivered",
        )
    updated = await repository.record_email_sent(
        invoice_id,
        actor=principal.sub,
        recipient=recipient,
        artifacts=list(object_names.values()),
    )
    return {
        "invoice": updated.as_dict(),
        "events": await repository.events(invoice_id),
        "delivery": {
            "recipient": recipient,
            "artifacts": list(object_names.values()),
        },
    }


@router.post("/{invoice_id}/credits")
async def generate_invoice_credit(
    invoice_id: UUID,
    payload: InvoiceCreditPayload,
    repository: CreditNoteRepository = Depends(get_credit_note_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    try:
        credit_note = await repository.issue(
            invoice_id,
            amount=payload.amount,
            reason=payload.reason,
            issue_date=payload.issue_date,
            actor=principal.sub,
        )
    except CreditNoteRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    invoice = await invoices.get_by_id(invoice_id)
    if invoice is not None:
        try:
            artifacts = await generate_credit_note_documents(
                credit_note,
                invoice,
                storage,
                validate_schematron=True,
            )
            credit_note = await repository.attach_artifacts(credit_note.id, artifacts)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"the credit note was issued, but its PDF/XML documents could not be generated: {exc}"
                ),
            ) from exc
    return {
        "credit_note": credit_note.as_dict(),
        "invoice": invoice.as_dict() if invoice is not None else None,
        "events": await invoices.events(invoice_id),
    }


@router.get("/{invoice_id}/credit-notes")
async def list_invoice_credit_notes(
    invoice_id: UUID,
    repository: CreditNoteRepository = Depends(get_credit_note_repository),
    invoices: InvoiceRepository = Depends(get_invoice_repository),
    offers: OfferRepository = Depends(get_offer_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN)),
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
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.ADMIN)),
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
