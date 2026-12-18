"""Procurement execution: purchase orders, supplier invoices and margins."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_email_account_service,
    get_object_storage,
    get_procurement_repository,
    get_quotation_sync_repository,
    get_smtp_notifier,
    get_supplier_quote_repository,
    get_supplier_repository,
    require_roles,
)
from src.api.schemas import (
    GoodsReceiptPayload,
    PurchaseOrderCreatePayload,
    PurchaseOrderSendPayload,
    PurchaseOrderStatusPayload,
    SupplierInvoicePayload,
    SupplierInvoiceResolutionPayload,
)
from src.api.security import Principal, Role
from src.config import Settings
from src.generators.delivery_note_pdf import build_delivery_note_pdf
from src.generators.po_pdf import build_purchase_order_pdf
from src.integrations.minio_client import MinioObjectStorage
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import AuditEventType, PurchaseOrderStatus, SupplierInvoiceStatus
from src.repositories.master_data_repository import SupplierRepository
from src.repositories.procurement_repository import (
    GoodsReceiptLineInput,
    ProcurementConflict,
    ProcurementNotFound,
    ProcurementRepository,
    ProcurementValidationError,
    SupplierInvoiceInput,
    SupplierInvoiceLineInput,
)
from src.repositories.quotation_sync_repository import QuotationSyncJobRepository
from src.repositories.supplier_quote_repository import SupplierQuoteRepository
from src.services.audit_service import AuditService, AuditServiceError
from src.services.branding import load_pdf_logo
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailNotFoundError,
    OutboundAttachment,
)
from src.services.procurement_service import PurchaseOrderTransitionError
from src.services.quotation_sync import queue_erpnext_document

router = APIRouter(prefix="/procurement", tags=["procurement"])

READ_ROLES = (Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)
WRITE_ROLES = (Role.ADMIN, Role.SALES)


def _procurement_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProcurementNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ProcurementConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=str(exc),
    )


@router.get("/accepted-quotes")
async def list_accepted_quotes(
    repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    """Accepted supplier quotes that do not yet have a purchase order."""

    quotes = await repository.list_accepted_without_order()
    return {
        "quotes": [
            {
                **quote.model_dump(mode="json"),
                "line_count": len(quote.lines),
            }
            for quote in quotes
        ],
        "count": len(quotes),
    }


@router.get("/purchase-orders")
async def list_purchase_orders(
    status_filter: PurchaseOrderStatus | None = Query(default=None, alias="status"),
    supplier_id: UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    rows = await repository.list_purchase_orders(
        status_filter=status_filter,
        supplier_id=supplier_id,
        search=search,
        limit=limit,
        offset=offset,
    )
    total = await repository.count_purchase_orders(
        status_filter=status_filter,
        supplier_id=supplier_id,
        search=search,
    )
    return {
        "purchase_orders": [row.as_dict() for row in rows],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/purchase-orders", status_code=status.HTTP_201_CREATED)
async def create_purchase_order(
    payload: PurchaseOrderCreatePayload,
    repository: ProcurementRepository = Depends(get_procurement_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    try:
        purchase_order = await repository.create_purchase_order_from_quote(
            payload.supplier_quote_id,
            requested_by=principal.sub,
            expected_delivery_date=payload.expected_delivery_date,
            notes=payload.notes,
            customer_offer_id=payload.customer_offer_id,
        )
    except (ProcurementNotFound, ProcurementConflict, ProcurementValidationError) as exc:
        raise _procurement_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.PURCHASE_ORDER_CREATED,
        actor=principal.sub,
        entity_type="purchase_order",
        entity_id=str(purchase_order.id),
        payload={
            "po_number": purchase_order.po_number,
            "supplier_id": str(purchase_order.supplier_id),
            "supplier_quote_id": str(purchase_order.supplier_quote_id),
            "total_net": str(purchase_order.total_net),
            "line_count": len(purchase_order.lines),
        },
    )
    return {"purchase_order": purchase_order.as_dict()}


@router.get("/purchase-orders/{purchase_order_id}")
async def get_purchase_order(
    purchase_order_id: UUID,
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    purchase_order = await repository.get_purchase_order(purchase_order_id)
    if purchase_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="purchase order not found")
    return {"purchase_order": purchase_order.as_dict()}


@router.post("/purchase-orders/{purchase_order_id}/status")
async def transition_purchase_order(
    purchase_order_id: UUID,
    payload: PurchaseOrderStatusPayload,
    repository: ProcurementRepository = Depends(get_procurement_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    if payload.status == PurchaseOrderStatus.PARTIALLY_DELIVERED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="PARTIALLY_DELIVERED is set automatically by recording a goods receipt",
        )
    before = await repository.get_purchase_order(purchase_order_id)
    if before is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="purchase order not found")
    try:
        purchase_order = await repository.transition_purchase_order(
            purchase_order_id,
            payload.status,
        )
    except ProcurementNotFound as exc:
        raise _procurement_error(exc) from exc
    except PurchaseOrderTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await audit.append(
        event_type=AuditEventType.PURCHASE_ORDER_STATUS_CHANGED,
        actor=principal.sub,
        entity_type="purchase_order",
        entity_id=str(purchase_order.id),
        payload={
            "po_number": purchase_order.po_number,
            "from": before.status,
            "to": purchase_order.status,
        },
    )
    return {"purchase_order": purchase_order.as_dict()}


@router.get("/purchase-orders/{purchase_order_id}/pdf")
async def download_purchase_order_pdf(
    purchase_order_id: UUID,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    suppliers: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
) -> Response:
    """Generate and download the branded Bestellung PDF."""

    purchase_order = await repository.get_purchase_order(purchase_order_id)
    if purchase_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="purchase order not found")
    supplier = await suppliers.get_supplier(purchase_order.supplier_id)
    content = build_purchase_order_pdf(
        purchase_order,
        supplier,
        settings,
        logo=await load_pdf_logo(storage),
    )
    filename = f"Bestellung-{purchase_order.po_number}.pdf"
    try:
        await audit.append(
            event_type=AuditEventType.PO_PDF_GENERATED,
            actor=principal.sub,
            entity_type="purchase_order",
            entity_id=str(purchase_order.id),
            payload={"po_number": purchase_order.po_number, "filename": filename},
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"purchase order PDF generated but audit logging failed: {exc}",
        ) from exc
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/purchase-orders/{purchase_order_id}/goods-receipts")
async def record_goods_receipt(
    purchase_order_id: UUID,
    payload: GoodsReceiptPayload,
    repository: ProcurementRepository = Depends(get_procurement_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    """Record received quantities and move the PO to PARTIALLY_DELIVERED / DELIVERED."""

    before = await repository.get_purchase_order(purchase_order_id)
    if before is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="purchase order not found")
    try:
        purchase_order = await repository.record_goods_receipt(
            purchase_order_id,
            tuple(
                GoodsReceiptLineInput(
                    purchase_order_line_id=line.purchase_order_line_id,
                    received_quantity=line.received_quantity,
                )
                for line in payload.lines
            ),
            delivery_date=payload.delivery_date,
            note=payload.note,
        )
    except (ProcurementNotFound, ProcurementConflict, ProcurementValidationError) as exc:
        raise _procurement_error(exc) from exc
    except PurchaseOrderTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await audit.append(
        event_type=AuditEventType.GOODS_RECEIPT_RECORDED,
        actor=principal.sub,
        entity_type="purchase_order",
        entity_id=str(purchase_order.id),
        payload={
            "po_number": purchase_order.po_number,
            "from_status": before.status,
            "to_status": purchase_order.status,
            "delivery_date": (
                payload.delivery_date.isoformat() if payload.delivery_date is not None else None
            ),
            "note": payload.note,
            "lines": [
                {
                    "purchase_order_line_id": str(line.purchase_order_line_id),
                    "received_quantity": str(line.received_quantity),
                }
                for line in payload.lines
            ],
        },
    )
    return {"purchase_order": purchase_order.as_dict()}


@router.get("/purchase-orders/{purchase_order_id}/delivery-note/pdf")
async def download_delivery_note_pdf(
    purchase_order_id: UUID,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    suppliers: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
) -> Response:
    """Generate and download the branded Lieferschein / Delivery Note PDF."""

    purchase_order = await repository.get_purchase_order(purchase_order_id)
    if purchase_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="purchase order not found")
    supplier = await suppliers.get_supplier(purchase_order.supplier_id)
    content = build_delivery_note_pdf(
        purchase_order,
        supplier,
        settings,
        logo=await load_pdf_logo(storage),
    )
    filename = f"Lieferschein-{purchase_order.po_number}.pdf"
    try:
        await audit.append(
            event_type=AuditEventType.DELIVERY_NOTE_PDF_GENERATED,
            actor=principal.sub,
            entity_type="purchase_order",
            entity_id=str(purchase_order.id),
            payload={"po_number": purchase_order.po_number, "filename": filename},
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"delivery note PDF generated but audit logging failed: {exc}",
        ) from exc
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/purchase-orders/{purchase_order_id}/send")
async def send_purchase_order(
    purchase_order_id: UUID,
    payload: PurchaseOrderSendPayload | None = None,
    settings: Settings = Depends(get_app_settings),
    storage: MinioObjectStorage = Depends(get_object_storage),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    suppliers: SupplierRepository = Depends(get_supplier_repository),
    email_service: EmailAccountService = Depends(get_email_account_service),
    smtp: SmtpNotifier = Depends(get_smtp_notifier),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    """Send a DRAFT purchase order to the supplier, or record an external send."""

    body = payload or PurchaseOrderSendPayload()
    purchase_order = await repository.get_purchase_order(purchase_order_id)
    if purchase_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="purchase order not found")
    if purchase_order.status != PurchaseOrderStatus.DRAFT.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="only a DRAFT purchase order can be sent",
        )

    supplier = await suppliers.get_supplier(purchase_order.supplier_id)
    recipient = (
        str(body.to_email)
        if body.to_email
        else (
            purchase_order.supplier_contact_email
            or (supplier.email if supplier is not None else None)
            or (supplier.primary_contact.email if supplier and supplier.primary_contact else None)
        )
    )
    if body.transport == "email" and not recipient:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="the supplier has no e-mail address",
        )

    channel: str | None = None
    if body.transport == "email":
        pdf = build_purchase_order_pdf(
            purchase_order,
            supplier,
            settings,
            logo=await load_pdf_logo(storage),
        )
        subject = body.subject or (
            f"Bestellung {purchase_order.po_number} / Purchase Order {purchase_order.po_number}"
        )
        if recipient is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="the supplier has no e-mail address",
            )
        if body.channel == "zoho" and not email_service.configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Zoho Mail is unavailable: no connected Zoho Mail account is configured",
            )
        if body.channel in {"auto", "zoho"} and email_service.configured:
            try:
                account = await email_service.default_account()
                await email_service.send_message(
                    account.id,
                    to_emails=(recipient,),
                    cc_emails=tuple(str(item) for item in body.cc_emails),
                    subject=subject,
                    body_text=(body.message or "").strip()
                    or f"Anbei erhalten Sie unsere Bestellung {purchase_order.po_number}.\n"
                    "Please find our purchase order attached.",
                    actor=principal.sub,
                    tender_id=purchase_order.tender_id,
                    attachments=(
                        OutboundAttachment(
                            filename=f"Bestellung-{purchase_order.po_number}.pdf",
                            content_type="application/pdf",
                            data=pdf,
                        ),
                    ),
                )
                channel = "zoho"
            except (EmailNotFoundError, EmailAccountServiceError) as exc:
                if body.channel == "zoho":
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Zoho Mail is unavailable: {exc}",
                    ) from exc

        if channel is None:
            if not smtp.configured:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="no connected Zoho Mail account and SMTP is not configured",
                )
            try:
                sent = await smtp.send_purchase_order(
                    recipient,
                    po_number=purchase_order.po_number,
                    supplier_name=purchase_order.supplier_name,
                    pdf=pdf,
                    subject=subject,
                    message_text=body.message,
                    cc_emails=tuple(str(item) for item in body.cc_emails),
                )
            except SmtpError as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"SMTP delivery failed: {exc}",
                ) from exc
            if not sent:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="the purchase order e-mail could not be delivered",
                )
            channel = "smtp"
    else:
        channel = "external"

    try:
        purchase_order = await repository.transition_purchase_order(
            purchase_order_id,
            PurchaseOrderStatus.SENT,
        )
    except PurchaseOrderTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ProcurementNotFound as exc:
        raise _procurement_error(exc) from exc

    await audit.append(
        event_type=AuditEventType.PO_SENT,
        actor=principal.sub,
        entity_type="purchase_order",
        entity_id=str(purchase_order.id),
        payload={
            "po_number": purchase_order.po_number,
            "transport": body.transport,
            "channel": channel,
            "recipient": recipient,
            "supplier_name": purchase_order.supplier_name,
        },
    )
    erpnext_result = await queue_erpnext_document(
        sync_jobs,
        settings,
        doctype="Purchase Order",
        reference_type="purchase_order",
        reference_id=purchase_order.id,
        reference=purchase_order.po_number,
    )
    return {
        "purchase_order": purchase_order.as_dict(),
        "transport": body.transport,
        "channel": channel,
        "recipient": recipient,
        "erpnext": erpnext_result,
    }


@router.get("/supplier-invoices")
async def list_supplier_invoices(
    status_filter: SupplierInvoiceStatus | None = Query(default=None, alias="status"),
    purchase_order_id: UUID | None = Query(default=None),
    exception_only: bool = Query(default=False),
    search: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    rows = await repository.list_supplier_invoices(
        status_filter=status_filter,
        purchase_order_id=purchase_order_id,
        exception_only=exception_only,
        search=search,
        limit=limit,
        offset=offset,
    )
    total = await repository.count_supplier_invoices(
        status_filter=status_filter,
        purchase_order_id=purchase_order_id,
        exception_only=exception_only,
        search=search,
    )
    return {
        "supplier_invoices": [row.as_dict() for row in rows],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/supplier-invoices", status_code=status.HTTP_201_CREATED)
async def create_supplier_invoice(
    payload: SupplierInvoicePayload,
    settings: Settings = Depends(get_app_settings),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    data = SupplierInvoiceInput(
        purchase_order_id=payload.purchase_order_id,
        invoice_number=payload.invoice_number,
        invoice_date=payload.invoice_date,
        delivery_date=payload.delivery_date,
        due_date=payload.due_date,
        total_net=payload.total_net,
        vat_rate=payload.vat_rate,
        notes=payload.notes,
        lines=tuple(
            SupplierInvoiceLineInput(
                purchase_order_line_id=line.purchase_order_line_id,
                quantity=line.quantity,
                unit_price_net=line.unit_price_net,
                description=line.description,
            )
            for line in payload.lines
        ),
    )
    try:
        invoice = await repository.create_supplier_invoice(data, received_by=principal.sub)
    except (ProcurementNotFound, ProcurementConflict, ProcurementValidationError) as exc:
        raise _procurement_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SUPPLIER_INVOICE_RECORDED,
        actor=principal.sub,
        entity_type="supplier_invoice",
        entity_id=str(invoice.id),
        payload={
            "invoice_number": invoice.invoice_number,
            "purchase_order_id": str(invoice.purchase_order_id),
            "po_number": invoice.po_number,
            "total_net": str(invoice.total_net),
            "status": invoice.status,
            "exception_codes": list(invoice.exception_codes),
        },
    )
    erpnext_result: dict[str, object] | None = None
    if invoice.status == SupplierInvoiceStatus.MATCHED.value:
        erpnext_result = await queue_erpnext_document(
            sync_jobs,
            settings,
            doctype="Purchase Invoice",
            reference_type="supplier_invoice",
            reference_id=invoice.id,
            reference=invoice.invoice_number,
        )
    return {"supplier_invoice": invoice.as_dict(), "erpnext": erpnext_result}


@router.get("/supplier-invoices/{invoice_id}")
async def get_supplier_invoice(
    invoice_id: UUID,
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    invoice = await repository.get_supplier_invoice(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier invoice not found")
    return {"supplier_invoice": invoice.as_dict()}


@router.post("/supplier-invoices/{invoice_id}/rematch")
async def rematch_supplier_invoice(
    invoice_id: UUID,
    settings: Settings = Depends(get_app_settings),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    try:
        invoice = await repository.rematch_supplier_invoice(invoice_id)
    except (ProcurementNotFound, ProcurementConflict, ProcurementValidationError) as exc:
        raise _procurement_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SUPPLIER_INVOICE_MATCHED,
        actor=principal.sub,
        entity_type="supplier_invoice",
        entity_id=str(invoice.id),
        payload={
            "invoice_number": invoice.invoice_number,
            "status": invoice.status,
            "exception_codes": list(invoice.exception_codes),
            "variance_net": str(invoice.variance_net),
        },
    )
    erpnext_result: dict[str, object] | None = None
    if invoice.status == SupplierInvoiceStatus.MATCHED.value:
        erpnext_result = await queue_erpnext_document(
            sync_jobs,
            settings,
            doctype="Purchase Invoice",
            reference_type="supplier_invoice",
            reference_id=invoice.id,
            reference=invoice.invoice_number,
        )
    return {"supplier_invoice": invoice.as_dict(), "erpnext": erpnext_result}


@router.post("/supplier-invoices/{invoice_id}/approve")
async def approve_supplier_invoice(
    invoice_id: UUID,
    payload: SupplierInvoiceResolutionPayload,
    settings: Settings = Depends(get_app_settings),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    """Accept a supplier invoice variance and keep it in actual cost."""

    return await _resolve_supplier_invoice(
        invoice_id,
        SupplierInvoiceStatus.APPROVED,
        payload.note,
        settings=settings,
        repository=repository,
        sync_jobs=sync_jobs,
        audit=audit,
        principal=principal,
    )


@router.post("/supplier-invoices/{invoice_id}/reject")
async def reject_supplier_invoice(
    invoice_id: UUID,
    payload: SupplierInvoiceResolutionPayload,
    settings: Settings = Depends(get_app_settings),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    sync_jobs: QuotationSyncJobRepository = Depends(get_quotation_sync_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
) -> dict[str, object]:
    """Reject a supplier invoice variance and exclude it from actual margin."""

    return await _resolve_supplier_invoice(
        invoice_id,
        SupplierInvoiceStatus.REJECTED,
        payload.note,
        settings=settings,
        repository=repository,
        sync_jobs=sync_jobs,
        audit=audit,
        principal=principal,
    )


async def _resolve_supplier_invoice(
    invoice_id: UUID,
    target: SupplierInvoiceStatus,
    note: str,
    *,
    settings: Settings,
    repository: ProcurementRepository,
    sync_jobs: QuotationSyncJobRepository,
    audit: AuditService,
    principal: Principal,
) -> dict[str, object]:
    try:
        invoice = await repository.resolve_supplier_invoice(
            invoice_id,
            target,
            note=note,
            actor=principal.sub,
        )
    except (ProcurementNotFound, ProcurementConflict, ProcurementValidationError) as exc:
        raise _procurement_error(exc) from exc
    await audit.append(
        event_type=(
            AuditEventType.SUPPLIER_INVOICE_APPROVED
            if target is SupplierInvoiceStatus.APPROVED
            else AuditEventType.SUPPLIER_INVOICE_REJECTED
        ),
        actor=principal.sub,
        entity_type="supplier_invoice",
        entity_id=str(invoice.id),
        payload={
            "invoice_number": invoice.invoice_number,
            "purchase_order_id": str(invoice.purchase_order_id),
            "po_number": invoice.po_number,
            "variance_net": str(invoice.variance_net),
            "exception_codes": list(invoice.exception_codes),
            "note": note,
        },
    )
    erpnext_result: dict[str, object] | None = None
    if target is SupplierInvoiceStatus.APPROVED:
        erpnext_result = await queue_erpnext_document(
            sync_jobs,
            settings,
            doctype="Purchase Invoice",
            reference_type="supplier_invoice",
            reference_id=invoice.id,
            reference=invoice.invoice_number,
        )
    return {
        "supplier_invoice": invoice.as_dict(),
        "erpnext": erpnext_result,
    }


@router.get("/margins")
async def list_margin_summaries(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    summaries = await repository.list_margin_summaries(limit=limit, offset=offset)
    return {
        "margins": [summary.as_dict() for summary in summaries],
        "count": len(summaries),
        "limit": limit,
        "offset": offset,
    }


@router.get("/margins/{offer_id}")
async def get_margin_summary(
    offer_id: UUID,
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    summary = await repository.get_margin_for_offer(offer_id)
    if summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="customer offer not found")
    return {"margin": summary.as_dict()}


@router.get("/health")
async def procurement_health(
    repository: ProcurementRepository = Depends(get_procurement_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    """Lightweight procurement counters for the workspace header."""

    exceptions = await repository.count_supplier_invoices(exception_only=True)
    orders = await repository.count_purchase_orders()
    return {
        "purchase_orders": orders,
        "exceptions": exceptions,
        "today": date.today().isoformat(),
    }
