"""Bridge CustomerOffer approval to ZUGFeRD/XRechnung artifacts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from src.api.schemas import InvoiceCreatePayload, InvoiceRequestPayload
from src.config import Settings
from src.generators.invoice_models import Invoice, InvoiceLine, InvoiceParty
from src.generators.xrechnung_generator import XRechnungGenerator
from src.generators.zugferd_generator import ZUGFeRDGenerator
from src.integrations.minio_client import (
    MinioObjectStorage,
    ObjectStorageError,
    object_name_for_invoice,
    object_name_for_invoice_number,
)
from src.models.enums import InvoiceStatus
from src.models.schemas import CustomerOffer, q2
from src.repositories.invoice_repository import (
    InvoiceRepository,
    InvoiceRepositoryError,
    StoredInvoice,
)

__all__ = [
    "InvoiceWiringError",
    "apply_active_invoice_state",
    "build_invoice",
    "build_standalone_invoice",
    "create_invoice_from_offer",
    "create_standalone_invoice",
    "generate_invoice_artifacts",
    "invoice_company_status",
    "missing_invoice_company_fields",
]

_INVOICE_COMPANY_FIELDS: tuple[tuple[str, str], ...] = (
    ("COMPANY_NAME", "company_name"),
    ("COMPANY_STREET", "company_street"),
    ("COMPANY_POSTAL_CODE", "company_postal_code"),
    ("COMPANY_CITY", "company_city"),
)


class InvoiceWiringError(ValueError):
    """Raised when an approved offer cannot be converted into an e-invoice."""


async def _rollback_repository(repository: Any) -> None:
    rollback = getattr(repository, "rollback", None)
    if callable(rollback):
        await rollback()
        return
    session = getattr(repository, "session", None)
    session_rollback = getattr(session, "rollback", None)
    if callable(session_rollback):
        await session_rollback()


def apply_active_invoice_state(
    offer: CustomerOffer,
    invoice: StoredInvoice | None,
) -> CustomerOffer:
    """Expose the active invoice (if any) on an offer response without persisting it."""

    if invoice is None:
        return offer
    status = getattr(invoice, "status", None)
    status_value = str(getattr(status, "value", status)) if status is not None else None
    if status_value in {InvoiceStatus.CANCELLED.value, InvoiceStatus.CREDITED.value}:
        return offer
    invoice_number = getattr(getattr(invoice, "invoice", None), "invoice_number", None)
    return offer.model_copy(
        update={
            "active_invoice_id": getattr(invoice, "id", None),
            "active_invoice_number": invoice_number,
            "active_invoice_status": status_value,
        }
    )


def missing_invoice_company_fields(settings: Settings) -> list[str]:
    """Return the required company address variables that are blank."""

    missing: list[str] = []
    for environment_name, attribute in _INVOICE_COMPANY_FIELDS:
        value = getattr(settings, attribute, None)
        if not isinstance(value, str) or not value.strip():
            missing.append(environment_name)
    return missing


def _company_address_error(missing: Sequence[str]) -> str:
    return (
        "Official invoice generation is blocked: missing required company address "
        f"settings ({', '.join(missing)}). Set COMPANY_NAME, COMPANY_STREET, "
        "COMPANY_POSTAL_CODE and COMPANY_CITY in .env, then restart the API before "
        "issuing official invoices or e-invoices."
    )


def invoice_company_status(settings: Settings) -> dict[str, Any]:
    """Expose the invoice sender identity and any blocking configuration gaps."""

    missing = missing_invoice_company_fields(settings)
    return {
        "complete": not missing,
        "missing_fields": missing,
        "required_fields": [name for name, _ in _INVOICE_COMPANY_FIELDS],
        "company_name": settings.company_name,
        "street": settings.company_street,
        "postal_code": settings.company_postal_code,
        "city": settings.company_city,
        "country_code": settings.company_country_code,
        "email": settings.company_email,
        "phone": settings.company_phone,
        "vat_id": settings.company_vat_id,
        "message": _company_address_error(missing) if missing else None,
    }


def _seller(settings: Settings) -> InvoiceParty:
    missing = missing_invoice_company_fields(settings)
    if missing:
        raise InvoiceWiringError(_company_address_error(missing))
    return InvoiceParty(
        name=settings.company_name,
        street=settings.company_street or "",
        city=settings.company_city or "",
        postal_code=settings.company_postal_code or "",
        country_code=settings.company_country_code,
        vat_id=settings.company_vat_id,
        email=settings.company_email,
        contact_name=settings.company_name,
        telephone=settings.company_phone,
        endpoint_id=settings.company_email,
    )


def build_invoice(
    offer: CustomerOffer,
    settings: Settings,
    request: InvoiceRequestPayload,
    *,
    issue_date: date | None = None,
) -> Invoice:
    if issue_date is not None:
        resolved_issue_date = issue_date
    elif request.issue_date is not None:
        resolved_issue_date = request.issue_date
    elif offer.approved_at is None:
        resolved_issue_date = datetime.now(UTC).date()
    else:
        resolved_issue_date = offer.approved_at.astimezone(UTC).date()

    lines = [
        InvoiceLine(
            line_id=index,
            name=line.description,
            quantity=line.quantity,
            unit=line.unit,
            unit_price=line.unit_price_net,
            line_total=line.total_net,
            vat_rate=line.vat_rate,
        )
        for index, line in enumerate(offer.lines, start=1)
    ]

    buyer_email = request.buyer.email or offer.customer_contact_email
    buyer = InvoiceParty(
        name=offer.customer_name,
        street=request.buyer.street,
        city=request.buyer.city,
        postal_code=request.buyer.postal_code,
        country_code=request.buyer.country_code,
        vat_id=request.buyer.vat_id,
        email=buyer_email,
        contact_name=offer.customer_name,
        endpoint_id=str(buyer_email) if buyer_email else None,
    )
    return Invoice(
        invoice_number=offer.offer_number,
        issue_date=resolved_issue_date,
        due_date=request.due_date,
        delivery_date=request.delivery_date,
        currency=offer.currency,
        seller=_seller(settings),
        buyer=buyer,
        buyer_reference=request.buyer_reference,
        order_reference=offer.customer_reference,
        lines=lines,
        total_net=offer.total_net,
        total_vat=offer.total_vat,
        total_gross=offer.total_gross,
        payment_terms=request.payment_terms,
        iban=request.iban or settings.company_iban,
    )


def build_standalone_invoice(
    request: InvoiceCreatePayload,
    settings: Settings,
    *,
    issue_date: date | None = None,
) -> Invoice:
    """Build an invoice directly from explicitly entered lines (no offer)."""

    if request.offer_id is not None:
        raise InvoiceWiringError("standalone invoice builder requires offer_id to be empty")
    if not request.lines:
        raise InvoiceWiringError("standalone invoice requires at least one line")
    buyer_name = (request.buyer_name or "").strip()
    if not buyer_name:
        raise InvoiceWiringError("standalone invoice requires a buyer name")
    if request.currency.value != "EUR":
        raise InvoiceWiringError("standalone e-invoices are issued in EUR only")
    if not (request.buyer_reference or "").strip():
        raise InvoiceWiringError("standalone invoices require a buyer reference (Leitweg-ID)")

    lines = [
        InvoiceLine(
            line_id=index,
            name=line.description,
            quantity=line.quantity,
            unit=line.unit,
            unit_price=line.unit_price_net,
            line_total=q2(line.quantity * line.unit_price_net),
            vat_rate=line.vat_rate,
        )
        for index, line in enumerate(request.lines, start=1)
    ]
    totals_by_rate: dict[Decimal, Decimal] = {}
    for line in lines:
        totals_by_rate[line.vat_rate] = totals_by_rate.get(line.vat_rate, Decimal("0.00")) + line.line_total
    total_net = q2(sum((line.line_total for line in lines), start=Decimal("0.00")))
    total_vat = q2(sum((q2(base * rate) for rate, base in totals_by_rate.items()), start=Decimal("0.00")))
    total_gross = q2(total_net + total_vat)
    buyer_email = request.buyer.email
    buyer = InvoiceParty(
        name=buyer_name,
        street=request.buyer.street,
        city=request.buyer.city,
        postal_code=request.buyer.postal_code,
        country_code=request.buyer.country_code,
        vat_id=request.buyer.vat_id,
        email=buyer_email,
        contact_name=buyer_name,
        endpoint_id=str(buyer_email) if buyer_email else None,
    )
    return Invoice(
        invoice_number="PENDING",
        issue_date=issue_date or request.issue_date or datetime.now(UTC).date(),
        due_date=request.due_date,
        delivery_date=request.delivery_date,
        currency=request.currency,
        seller=_seller(settings),
        buyer=buyer,
        buyer_reference=request.buyer_reference,
        order_reference=request.order_reference,
        lines=lines,
        total_net=total_net,
        total_vat=total_vat,
        total_gross=total_gross,
        payment_terms=request.payment_terms,
        iban=request.iban or settings.company_iban,
    )


async def _generate_and_store(
    invoice: Invoice,
    offer_number: str,
    storage: MinioObjectStorage,
    *,
    reissue: bool,
    invoice_id: Any | None = None,
) -> dict[str, Any]:
    """Build the compliant documents and store them under a stable object key."""

    try:
        xrechnung = XRechnungGenerator().build(invoice)
        zugferd = ZUGFeRDGenerator().build(invoice)
    except Exception as exc:
        raise InvoiceWiringError(f"invoice generation failed: {exc}") from exc

    if reissue:
        xml_key = object_name_for_invoice_number(invoice.invoice_number, "xml")
        pdf_key = object_name_for_invoice_number(invoice.invoice_number, "pdf")
    else:
        xml_key = object_name_for_invoice(offer_number, "xml")
        pdf_key = object_name_for_invoice(offer_number, "pdf")
    await storage.put_bytes(xml_key, xrechnung, "application/xml")
    await storage.put_bytes(pdf_key, zugferd, "application/pdf")
    base = (
        f"/api/v1/invoices/{invoice_id}/documents"
        if invoice_id is not None
        else f"/api/v1/approvals/{offer_number}/documents"
    )
    return {
        "xrechnung": {
            "object_name": xml_key,
            "download_url": f"{base}/xrechnung",
            "media_type": "application/xml",
        },
        "zugferd": {
            "object_name": pdf_key,
            "download_url": f"{base}/zugferd",
            "media_type": "application/pdf",
        },
    }


async def generate_invoice_artifacts(
    offer: CustomerOffer,
    settings: Settings,
    request: InvoiceRequestPayload,
    storage: MinioObjectStorage,
    *,
    invoice_repository: InvoiceRepository | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Generate XML/PDF and persist both in MinIO under the invoice prefix.

    This is the approval-time path: an existing active invoice is reused, while
    a cancelled/fully-credited invoice is replaced by a new gapless number.
    """

    invoice = build_invoice(offer, settings, request)
    stored_invoice = None
    reissue = False
    created_new = False
    if invoice_repository is not None:
        try:
            stored_invoice = await invoice_repository.get_by_offer(offer.id)
            if stored_invoice is None:
                stored_invoice = await invoice_repository.create(
                    invoice,
                    offer_id=offer.id,
                    actor=actor,
                    allow_reissue=True,
                    commit=False,
                )
                created_new = True
            elif stored_invoice.status in {InvoiceStatus.CANCELLED, InvoiceStatus.CREDITED}:
                stored_invoice = await invoice_repository.create(
                    invoice,
                    offer_id=offer.id,
                    actor=actor,
                    allow_reissue=True,
                    commit=False,
                )
                created_new = True
                reissue = True
            invoice = stored_invoice.invoice
        except InvoiceRepositoryError as exc:
            raise InvoiceWiringError(f"invoice persistence failed: {exc}") from exc

    try:
        artifacts = await _generate_and_store(
            invoice,
            offer.offer_number,
            storage,
            reissue=reissue,
            invoice_id=stored_invoice.id if stored_invoice is not None else None,
        )
    except Exception:
        if created_new and invoice_repository is not None:
            await _rollback_repository(invoice_repository)
        raise
    if invoice_repository is not None and stored_invoice is not None:
        try:
            await invoice_repository.attach_artifacts(stored_invoice.id, artifacts)
        except Exception as exc:
            if created_new:
                await _rollback_repository(invoice_repository)
            if isinstance(exc, InvoiceRepositoryError):
                raise InvoiceWiringError(f"invoice artifact persistence failed: {exc}") from exc
            raise
    return artifacts


async def create_invoice_from_offer(
    offer: CustomerOffer,
    settings: Settings,
    request: InvoiceRequestPayload,
    storage: MinioObjectStorage,
    *,
    invoice_repository: InvoiceRepository,
    actor: str | None = None,
) -> tuple[StoredInvoice, dict[str, Any]]:
    """Issue a fresh invoice for an already approved/sent/accepted offer."""

    existing = await invoice_repository.get_by_offer(offer.id)
    if existing is not None and existing.status not in {
        InvoiceStatus.CANCELLED,
        InvoiceStatus.CREDITED,
    }:
        raise InvoiceWiringError(
            f"offer {offer.offer_number} already has active invoice {existing.invoice.invoice_number}"
        )
    invoice = build_invoice(
        offer,
        settings,
        request,
        issue_date=request.issue_date or datetime.now(UTC).date(),
    )
    try:
        stored = await invoice_repository.create(
            invoice,
            offer_id=offer.id,
            actor=actor,
            allow_reissue=True,
            commit=False,
        )
    except InvoiceRepositoryError as exc:
        raise InvoiceWiringError(f"invoice persistence failed: {exc}") from exc

    try:
        artifacts = await _generate_and_store(
            stored.invoice,
            offer.offer_number,
            storage,
            reissue=existing is not None,
            invoice_id=stored.id,
        )
        stored = await invoice_repository.attach_artifacts(stored.id, artifacts)
    except Exception as exc:
        await _rollback_repository(invoice_repository)
        if isinstance(exc, (InvoiceWiringError, ObjectStorageError)):
            raise
        if isinstance(exc, InvoiceRepositoryError):
            raise InvoiceWiringError(f"invoice artifact persistence failed: {exc}") from exc
        raise InvoiceWiringError(f"invoice artifact generation failed: {exc}") from exc
    return stored, artifacts


async def create_standalone_invoice(
    request: InvoiceCreatePayload,
    settings: Settings,
    storage: MinioObjectStorage,
    *,
    invoice_repository: InvoiceRepository,
    actor: str,
) -> tuple[StoredInvoice, dict[str, Any]]:
    """Issue a fresh gapless invoice directly without a preceding offer."""

    invoice = build_standalone_invoice(request, settings)
    try:
        stored = await invoice_repository.create(
            invoice,
            offer_id=None,
            actor=actor,
            owner=actor,
            allow_reissue=True,
            commit=False,
        )
    except InvoiceRepositoryError as exc:
        raise InvoiceWiringError(f"invoice persistence failed: {exc}") from exc
    try:
        artifacts = await _generate_and_store(
            stored.invoice,
            stored.invoice.invoice_number,
            storage,
            reissue=False,
            invoice_id=stored.id,
        )
        stored = await invoice_repository.attach_artifacts(stored.id, artifacts)
    except Exception as exc:
        await _rollback_repository(invoice_repository)
        if isinstance(exc, (InvoiceWiringError, ObjectStorageError)):
            raise
        if isinstance(exc, InvoiceRepositoryError):
            raise InvoiceWiringError(f"invoice artifact persistence failed: {exc}") from exc
        raise InvoiceWiringError(f"invoice artifact generation failed: {exc}") from exc
    return stored, artifacts
