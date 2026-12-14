"""Bridge CustomerOffer approval to ZUGFeRD/XRechnung artifacts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from src.api.schemas import InvoiceRequestPayload
from src.config import Settings
from src.generators.invoice_models import Invoice, InvoiceLine, InvoiceParty
from src.generators.xrechnung_generator import XRechnungGenerator
from src.generators.zugferd_generator import ZUGFeRDGenerator
from src.integrations.minio_client import (
    MinioObjectStorage,
    object_name_for_invoice,
    object_name_for_invoice_number,
)
from src.models.enums import InvoiceStatus
from src.models.schemas import CustomerOffer
from src.repositories.invoice_repository import (
    InvoiceRepository,
    InvoiceRepositoryError,
    StoredInvoice,
)

__all__ = [
    "InvoiceWiringError",
    "build_invoice",
    "create_invoice_from_offer",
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


async def _generate_and_store(
    invoice: Invoice,
    offer_number: str,
    storage: MinioObjectStorage,
    *,
    reissue: bool,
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
    return {
        "xrechnung": {
            "object_name": xml_key,
            "download_url": f"/api/v1/approvals/{offer_number}/documents/xrechnung",
            "media_type": "application/xml",
        },
        "zugferd": {
            "object_name": pdf_key,
            "download_url": f"/api/v1/approvals/{offer_number}/documents/zugferd",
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
    if invoice_repository is not None:
        try:
            stored_invoice = await invoice_repository.get_by_offer(offer.id)
            if stored_invoice is None:
                stored_invoice = await invoice_repository.create(
                    invoice,
                    offer_id=offer.id,
                    actor=actor,
                    allow_reissue=True,
                )
            elif stored_invoice.status in {InvoiceStatus.CANCELLED, InvoiceStatus.CREDITED}:
                stored_invoice = await invoice_repository.create(
                    invoice,
                    offer_id=offer.id,
                    actor=actor,
                    allow_reissue=True,
                )
                reissue = True
            invoice = stored_invoice.invoice
        except InvoiceRepositoryError as exc:
            raise InvoiceWiringError(f"invoice persistence failed: {exc}") from exc

    artifacts = await _generate_and_store(
        invoice,
        offer.offer_number,
        storage,
        reissue=reissue,
    )
    if invoice_repository is not None and stored_invoice is not None:
        try:
            await invoice_repository.attach_artifacts(stored_invoice.id, artifacts)
        except InvoiceRepositoryError as exc:
            raise InvoiceWiringError(f"invoice artifact persistence failed: {exc}") from exc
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
        issue_date=datetime.now(UTC).date(),
    )
    try:
        stored = await invoice_repository.create(
            invoice,
            offer_id=offer.id,
            actor=actor,
            allow_reissue=True,
        )
    except InvoiceRepositoryError as exc:
        raise InvoiceWiringError(f"invoice persistence failed: {exc}") from exc

    artifacts = await _generate_and_store(
        stored.invoice,
        offer.offer_number,
        storage,
        reissue=existing is not None,
    )
    try:
        stored = await invoice_repository.attach_artifacts(stored.id, artifacts)
    except InvoiceRepositoryError as exc:
        raise InvoiceWiringError(f"invoice artifact persistence failed: {exc}") from exc
    return stored, artifacts
