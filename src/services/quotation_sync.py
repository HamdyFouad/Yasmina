"""Background ERPNext quotation sync using the durable outbox."""

from __future__ import annotations

import logging
import os
import socket
from asyncio import Event
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.integrations.erpnext_client import (
    ERPNextClient,
    ERPNextError,
    ERPNextNotConfigured,
    ERPSyncResult,
)
from src.integrations.telegram_notifier import TelegramNotifier
from src.models.enums import AuditEventType
from src.repositories.credit_note_repository import CreditNoteRepository
from src.repositories.invoice_repository import InvoiceRepository, StoredInvoice
from src.repositories.offer_repository import OfferRepository, OfferRepositoryError
from src.repositories.procurement_repository import ProcurementRepository
from src.repositories.quotation_sync_repository import (
    QuotationSyncJobRepository,
    QuotationSyncJobView,
    QuotationSyncRepositoryError,
)
from src.services.audit_service import AuditService

__all__ = [
    "failure_alert_text",
    "process_quotation_sync_jobs_once",
    "queue_erpnext_document",
    "quotation_sync_backoff",
]

logger = logging.getLogger("yasmina.quotation_sync")


async def queue_erpnext_document(
    jobs: QuotationSyncJobRepository,
    settings: Settings,
    *,
    doctype: str,
    reference_type: str,
    reference_id: UUID,
    reference: str,
    offer_id: UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Queue one ERPNext document on the durable outbox (idempotent).

    The HTTP request never calls ERPNext directly: it only commits the outbox
    row, and the background worker retries the external call with backoff.
    Unconfigured deployments skip the queue instead of accumulating jobs that
    the worker would never process.
    """

    if not ERPNextClient(settings).configured:
        return {
            "status": "skipped",
            "reason": "ERPNext API credentials are not configured",
            "doctype": doctype,
            "job_id": None,
            "created": False,
            "reference": reference,
        }
    job, queued = await jobs.enqueue_document(
        doctype,
        reference_type,
        reference_id,
        reference=reference,
        offer_id=offer_id,
        payload=payload,
        max_attempts=settings.quotation_sync_max_attempts,
    )
    return {
        "status": "queued",
        "doctype": doctype,
        "job_id": str(job.id),
        "created": queued,
        "reference": reference,
    }


def quotation_sync_backoff(attempts: int, base_seconds: int) -> int:
    """Exponential backoff for an outbox attempt (capped at one hour)."""

    exponent = max(0, attempts - 1)
    return int(min(3600, max(1, base_seconds) * (2**exponent)))


async def process_quotation_sync_jobs_once(
    *,
    settings: Settings,
    limit: int | None = None,
    worker_id: str | None = None,
    stop_event: Event | None = None,
    notifier: TelegramNotifier | None = None,
) -> list[dict[str, Any]]:
    """Claim and process queued ERPNext quotation jobs.

    ERPNext calls happen outside the approval request. Each failure is recorded
    on the job row and retried with exponential backoff; the offer is only
    updated after the quotation has been created and the audit event is staged
    in the same transaction. A job that exhausts its attempts fires one
    best-effort Telegram alert when the bot is configured.
    """

    client = ERPNextClient(settings)
    if not client.configured:
        await client.aclose()
        logger.info("ERPNext is not configured; quotation sync queue left untouched")
        return []

    active_worker = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    active_notifier = notifier
    if active_notifier is None:
        candidate = TelegramNotifier(settings)
        active_notifier = candidate if candidate.configured else None
    batch_size = max(1, limit or settings.quotation_sync_batch_size)
    factory = get_session_factory(settings)
    summaries: list[dict[str, Any]] = []
    try:
        async with factory() as session:
            jobs = QuotationSyncJobRepository(session)
            offers = OfferRepository(session)
            invoices = InvoiceRepository(session)
            credit_notes = CreditNoteRepository(session)
            procurement = ProcurementRepository(session)
            audit = AuditService(session)
            claimed = await jobs.claim_pending(limit=batch_size, worker_id=active_worker)
            for job in claimed:
                if stop_event is not None and stop_event.is_set():
                    await jobs.release(job.id)
                    summaries.append(
                        {"job_id": str(job.id), "offer_number": job.offer_number, "status": "cancelled"}
                    )
                    continue
                summary = await _process_one(
                    job,
                    jobs=jobs,
                    offers=offers,
                    audit=audit,
                    client=client,
                    settings=settings,
                    notifier=active_notifier,
                    invoices=invoices,
                    credit_notes=credit_notes,
                    procurement=procurement,
                )
                summaries.append(summary)
    finally:
        await client.aclose()
        await dispose_engine()
    return summaries


async def _process_one(
    job: QuotationSyncJobView,
    *,
    jobs: QuotationSyncJobRepository,
    offers: OfferRepository,
    audit: AuditService,
    client: ERPNextClient,
    settings: Settings,
    notifier: TelegramNotifier | None = None,
    invoices: InvoiceRepository | None = None,
    credit_notes: CreditNoteRepository | None = None,
    procurement: ProcurementRepository | None = None,
) -> dict[str, Any]:
    async def _record_failure(exc: Exception) -> dict[str, Any]:
        await jobs.session.rollback()
        status = await jobs.fail(
            job.id,
            str(exc),
            retry_backoff_seconds=quotation_sync_backoff(
                job.attempts,
                settings.quotation_sync_backoff_seconds,
            ),
        )
        if status == "failed" and notifier is not None:
            await _notify_terminal_failure(notifier, job, str(exc))
        return {
            "job_id": str(job.id),
            "offer_number": job.offer_number,
            "doctype": job.doctype,
            "status": status,
            "error": str(exc),
        }

    try:
        if job.doctype == "Quotation":
            return await _process_quotation(job, jobs=jobs, offers=offers, audit=audit, client=client)
        return await _process_document(
            job,
            jobs=jobs,
            offers=offers,
            audit=audit,
            client=client,
            settings=settings,
            invoices=invoices,
            credit_notes=credit_notes,
            procurement=procurement,
        )
    except ERPNextNotConfigured as exc:
        await jobs.skip(job.id, f"ERPNext is not configured: {exc}")
        return {
            "job_id": str(job.id),
            "offer_number": job.offer_number,
            "doctype": job.doctype,
            "status": "skipped",
        }
    except (
        ERPNextError,
        OfferRepositoryError,
        QuotationSyncRepositoryError,
    ) as exc:
        return await _record_failure(exc)
    except Exception as exc:  # pragma: no cover - defensive worker boundary
        logger.exception("unexpected erpnext sync failure job=%s", job.id)
        return await _record_failure(exc)


async def _process_quotation(
    job: QuotationSyncJobView,
    *,
    jobs: QuotationSyncJobRepository,
    offers: OfferRepository,
    audit: AuditService,
    client: ERPNextClient,
) -> dict[str, Any]:
    if job.offer_id is None:
        await jobs.skip(job.id, "quotation job is missing its offer reference")
        return {
            "job_id": str(job.id),
            "offer_number": job.offer_number,
            "doctype": job.doctype,
            "status": "skipped",
        }

    stored = await offers.get(job.offer_id)
    if stored is None:
        await jobs.skip(job.id, "offer row disappeared")
        return {
            "job_id": str(job.id),
            "offer_number": job.offer_number,
            "doctype": job.doctype,
            "status": "skipped",
        }

    if stored.offer.erpnext_quotation_name:
        await jobs.complete(job.id, quotation_name=stored.offer.erpnext_quotation_name)
        return {
            "job_id": str(job.id),
            "offer_number": job.offer_number,
            "doctype": job.doctype,
            "status": "succeeded",
            "quotation_name": stored.offer.erpnext_quotation_name,
        }

    quotation = await client.create_quotation(stored.offer)
    await audit.append(
        event_type=AuditEventType.ERP_QUOTATION_CREATED,
        actor="quotation_sync_worker",
        entity_type="customer_offer",
        entity_id=str(stored.offer.id),
        payload={
            "offer_number": stored.offer.offer_number,
            "quotation_name": quotation.name,
            "created": quotation.created,
            "approved_by": stored.offer.approved_by,
            "job_id": str(job.id),
            "attempt": job.attempts,
        },
        commit=False,
    )
    updated = stored.offer.model_copy(update={"erpnext_quotation_name": quotation.name})
    await offers.save(updated, commit=False)
    await jobs.complete(job.id, quotation_name=quotation.name)
    return {
        "job_id": str(job.id),
        "offer_number": job.offer_number,
        "doctype": job.doctype,
        "status": "succeeded",
        "quotation_name": quotation.name,
    }


_AUDIT_EVENTS: dict[str, AuditEventType] = {
    "Sales Order": AuditEventType.ERP_SALES_ORDER_CREATED,
    "Purchase Order": AuditEventType.ERP_PURCHASE_ORDER_CREATED,
    "Sales Invoice": AuditEventType.ERP_SALES_INVOICE_CREATED,
    "Purchase Invoice": AuditEventType.ERP_PURCHASE_INVOICE_CREATED,
    "Payment Entry": AuditEventType.ERP_PAYMENT_ENTRY_CREATED,
}


def _summary(
    job: QuotationSyncJobView,
    status: str,
    *,
    document_name: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "job_id": str(job.id),
        "offer_number": job.offer_number,
        "doctype": job.doctype,
        "status": status,
    }
    if document_name is not None:
        summary["document_name"] = document_name
    if error is not None:
        summary["error"] = error
    return summary


async def _process_document(
    job: QuotationSyncJobView,
    *,
    jobs: QuotationSyncJobRepository,
    offers: OfferRepository,
    audit: AuditService,
    client: ERPNextClient,
    settings: Settings,
    invoices: InvoiceRepository | None,
    credit_notes: CreditNoteRepository | None,
    procurement: ProcurementRepository | None,
) -> dict[str, Any]:
    if job.reference_id is None:
        await jobs.skip(job.id, f"{job.doctype} job is missing its reference")
        return _summary(job, "skipped")

    document = await _resolve_document(
        job,
        jobs=jobs,
        offers=offers,
        client=client,
        invoices=invoices,
        credit_notes=credit_notes,
        procurement=procurement,
    )
    if document is None:
        return _summary(job, "skipped")

    existing, create = document
    if existing is not None:
        await jobs.complete(job.id, quotation_name=existing)
        return _summary(job, "succeeded", document_name=existing)

    created = await create()
    is_credit_note = job.doctype == "Sales Invoice" and job.reference_type == "credit_note"
    event_type = AuditEventType.ERP_CREDIT_NOTE_CREATED if is_credit_note else _AUDIT_EVENTS[job.doctype]
    payload: dict[str, Any] = {
        "reference": job.offer_number,
        "doctype": job.doctype,
        "document_name": created.name,
        "created": created.created,
        "job_id": str(job.id),
        "attempt": job.attempts,
        "reference_type": job.reference_type,
    }
    if is_credit_note:
        payload["document_kind"] = "credit_note"
    await audit.append(
        event_type=event_type,
        actor="quotation_sync_worker",
        entity_type=job.reference_type,
        entity_id=str(job.reference_id),
        payload=payload,
        commit=False,
    )
    await jobs.complete(job.id, quotation_name=created.name)
    return _summary(job, "succeeded", document_name=created.name)


async def _resolve_document(
    job: QuotationSyncJobView,
    *,
    jobs: QuotationSyncJobRepository,
    offers: OfferRepository,
    client: ERPNextClient,
    invoices: InvoiceRepository | None,
    credit_notes: CreditNoteRepository | None,
    procurement: ProcurementRepository | None,
) -> tuple[str | None, Callable[[], Awaitable[ERPSyncResult]]] | None:
    """Load the source row for a queued document and return its create call."""

    if job.reference_id is None:
        await jobs.skip(job.id, f"{job.doctype} job is missing its reference")
        return None

    if job.doctype == "Sales Order":
        stored = await offers.get(job.reference_id)
        if stored is None:
            await jobs.skip(job.id, "offer row disappeared")
            return None
        return job.document_name, lambda: client.create_sales_order(stored.offer)

    if job.doctype == "Purchase Order":
        if procurement is None:
            await jobs.skip(job.id, "procurement repository unavailable")
            return None
        purchase_order = await procurement.get_purchase_order(job.reference_id)
        if purchase_order is None:
            await jobs.skip(job.id, "purchase order row disappeared")
            return None
        return job.document_name, lambda: client.create_purchase_order(purchase_order)

    if job.doctype == "Purchase Invoice":
        if procurement is None:
            await jobs.skip(job.id, "procurement repository unavailable")
            return None
        supplier_invoice = await procurement.get_supplier_invoice(job.reference_id)
        if supplier_invoice is None:
            await jobs.skip(job.id, "supplier invoice row disappeared")
            return None
        return job.document_name, lambda: client.create_purchase_invoice(supplier_invoice)

    if job.doctype == "Sales Invoice" and job.reference_type == "credit_note":
        if credit_notes is None or invoices is None:
            await jobs.skip(job.id, "credit note repository unavailable")
            return None
        note = await credit_notes.get(job.reference_id)
        if note is None:
            await jobs.skip(job.id, "credit note row disappeared")
            return None
        original_invoice = await invoices.get_by_id(note.invoice_id)
        if original_invoice is None:
            await jobs.skip(job.id, "invoice behind credit note disappeared")
            return None
        sales_invoice_name = await _sales_invoice_document_name(
            jobs,
            original_invoice.id,
            original_invoice.invoice.invoice_number,
        )
        return job.document_name, lambda: client.create_credit_note(
            note,
            original_invoice,
            sales_invoice_name=sales_invoice_name,
        )

    if job.doctype in {"Sales Invoice", "Payment Entry"}:
        if invoices is None:
            await jobs.skip(job.id, "invoice repository unavailable")
            return None
        invoice_reference = job.reference_id
        if job.doctype == "Payment Entry" and job.payload.get("invoice_id"):
            try:
                invoice_reference = UUID(str(job.payload["invoice_id"]))
            except (TypeError, ValueError, AttributeError):
                await jobs.skip(job.id, "payment job has an invalid invoice reference")
                return None
        stored_invoice = await invoices.get_by_id(invoice_reference)
        if stored_invoice is None:
            await jobs.skip(job.id, "invoice row disappeared")
            return None
        if job.doctype == "Sales Invoice":
            stored_offer = (
                await offers.get(stored_invoice.offer_id) if stored_invoice.offer_id is not None else None
            )
            if stored_invoice.offer_id is not None and stored_offer is None:
                await jobs.skip(job.id, "offer behind invoice disappeared")
                return None
            return job.document_name, lambda: client.create_sales_invoice(
                stored_invoice, stored_offer.offer if stored_offer is not None else None
            )
        amount = _payment_amount(job, stored_invoice)
        reference = str(job.payload.get("reference") or "").strip() or None
        if reference is None:
            reference = f"{stored_invoice.invoice.invoice_number}-PAY-{job.reference_id}"
        sales_invoice_name = await _sales_invoice_document_name(
            jobs,
            stored_invoice.id,
            stored_invoice.invoice.invoice_number,
        )
        payment_date: date | None = None
        raw_payment_date = job.payload.get("payment_date")
        if raw_payment_date:
            try:
                payment_date = date.fromisoformat(str(raw_payment_date)[:10])
            except ValueError:
                payment_date = None
        return job.document_name, lambda: client.create_payment_entry(
            stored_invoice,
            amount=amount,
            reference=reference,
            sales_invoice_name=sales_invoice_name,
            payment_date=payment_date,
        )

    await jobs.skip(job.id, f"unsupported ERPNext document type {job.doctype}")
    return None


async def _sales_invoice_document_name(
    jobs: QuotationSyncJobRepository,
    invoice_id: UUID,
    fallback: str,
) -> str:
    """Resolve the ERPNext Sales Invoice docname from the parent outbox job."""

    getter = getattr(jobs, "get_by_document", None)
    if getter is None:
        return fallback
    parent_job = await getter("Sales Invoice", "customer_invoice", invoice_id)
    if parent_job is None:
        return fallback
    document_name = getattr(parent_job, "quotation_name", None) or getattr(parent_job, "document_name", None)
    return str(document_name) if document_name else fallback


def _payment_amount(job: QuotationSyncJobView, stored: StoredInvoice) -> Decimal:
    """Recorded payment amount, falling back to the invoice's paid total."""

    raw = job.payload.get("amount")
    if raw is not None:
        try:
            amount = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            amount = Decimal("0")
        if amount > 0:
            return amount
    if stored.paid_amount > 0:
        return Decimal(stored.paid_amount)
    return Decimal(stored.invoice.total_gross)


def failure_alert_text(job: QuotationSyncJobView, error: str) -> str:
    """Telegram message for an outbox job that exhausted its retries."""

    return (
        f"ERPNext {job.doctype} sync failed\n"
        f"Reference: {job.offer_number}\n"
        f"Attempts: {job.attempts}/{job.max_attempts}\n"
        f"Error: {error}"
    )[:3900]


async def _notify_terminal_failure(
    notifier: TelegramNotifier,
    job: QuotationSyncJobView,
    error: str,
) -> None:
    """Best-effort alert; a notifications outage never breaks the worker."""

    try:
        await notifier.notify(failure_alert_text(job, error))
    except Exception:  # pragma: no cover - defensive notification boundary
        logger.exception("telegram alert for failed quotation sync job %s", job.id)
