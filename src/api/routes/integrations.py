"""n8n RFQ dispatch and supplier-quote callback endpoints."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_email_account_service,
    get_integration_repository,
    get_n8n_client,
    get_private_purchases_service,
    get_session,
    get_smtp_notifier,
    get_supplier_quote_repository,
    get_tender_repository,
    require_roles,
)
from src.api.schemas import (
    RFQDispatchPayload,
    SupplierQuoteCallbackPayload,
    parse_supplier_quotes,
)
from src.api.security import Principal, Role
from src.config import Settings
from src.integrations.n8n_client import (
    N8nClient,
    N8nConfigurationError,
    N8nError,
    N8nSignatureError,
    build_rfq_payload,
)
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import AuditEventType
from src.repositories.integration_repository import IntegrationRepository
from src.repositories.supplier_quote_repository import (
    SupplierQuoteRepository,
    SupplierQuoteRepositoryError,
)
from src.repositories.tender_repository import TenderRepository
from src.services.audit_service import AuditService, AuditServiceError
from src.services.email_accounts import EmailAccountService, EmailAccountServiceError
from src.services.private_procurement import PrivateProcurementService
from src.services.rfq_mailer import build_rfq_email

__all__ = ["router"]

logger = logging.getLogger("yasmina.integrations")
router = APIRouter(prefix="/integrations", tags=["integrations"])

_DISPATCH_OPERATION = "n8n.rfq.dispatch"
_SMTP_DISPATCH_OPERATION = "smtp.rfq.dispatch"
_ZOHO_DISPATCH_OPERATION = "zoho_oauth.rfq.dispatch"
_QUOTE_INGEST_OPERATION = "n8n.supplier_quote.ingest"
_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def _require_idempotency_key(value: str | None) -> str:
    if value is None or not value.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    key = value.strip()
    if not _KEY_PATTERN.fullmatch(key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key must be 1-128 characters of letters, digits, '.', '_', ':' or '-'",
        )
    return key


def _request_hash(payload: Any) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _ensure_tender_access(tender: Any, principal: Principal) -> None:
    """Match the tender workspace rule: pure sales users act only on their tenders."""

    if Role.ADMIN in principal.roles:
        return
    if Role.SALES in principal.roles and tender.owner is not None and tender.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only dispatch RFQs for tenders they own",
        )


def _reject_key_reuse(
    *,
    operation: str,
    request_hash: str,
    record_operation: str,
    record_hash: str,
) -> None:
    if record_operation != operation:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key is already used for another operation",
        )
    if record_hash != request_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key was already used with a different payload",
        )


@router.post("/rfq/dispatch")
async def dispatch_rfq(
    payload: RFQDispatchPayload,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
    tender_repository: TenderRepository = Depends(get_tender_repository),
    repository: IntegrationRepository = Depends(get_integration_repository),
    n8n: N8nClient = Depends(get_n8n_client),
    smtp: SmtpNotifier = Depends(get_smtp_notifier),
    email_accounts: EmailAccountService = Depends(get_email_account_service),
    settings: Settings = Depends(get_app_settings),
    audit: AuditService = Depends(get_audit_service),
    private_service: PrivateProcurementService = Depends(get_private_purchases_service),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Dispatch an RFQ through n8n, direct SMTP, or the connected Zoho mailbox."""

    key = _require_idempotency_key(idempotency_key)
    transport = settings.rfq_dispatch_transport if payload.transport == "auto" else payload.transport
    if transport == "n8n":
        if not n8n.configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="n8n webhook URL or HMAC secret is not configured",
            )
        operation = _DISPATCH_OPERATION
    elif transport == "zoho_oauth":
        if not settings.zoho_oauth_configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Zoho OAuth is not configured; set ZOHO_OAUTH_CLIENT_ID and client secret",
            )
        try:
            zoho_account = await email_accounts.default_account()
        except EmailAccountServiceError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        operation = _ZOHO_DISPATCH_OPERATION
    else:
        if not smtp.configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="SMTP is not configured; set SMTP_HOST and SMTP_FROM_EMAIL",
            )
        operation = _SMTP_DISPATCH_OPERATION

    persisted_tender_id = None
    if payload.private_purchase_id is not None:
        try:
            tender = await private_service.rfq_tender(
                payload.private_purchase_id,
                actor=principal.sub,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="private opportunity not found",
            ) from exc
    else:
        assert payload.tender_id is not None
        stored = await tender_repository.get(payload.tender_id)
        if stored is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tender not found")
        _ensure_tender_access(stored.tender, principal)
        tender = stored.tender
        persisted_tender_id = stored.tender.id

    if payload.private_purchase_id is not None:
        audit_entity_type = "private_opportunity"
        audit_entity_id = str(payload.private_purchase_id)
    else:
        audit_entity_type = "tender"
        audit_entity_id = str(tender.id)

    request_hash = _request_hash(payload.model_dump(mode="json"))
    record, created = await repository.reserve(
        key=key,
        operation=operation,
        request_hash=request_hash,
        stale_after_seconds=settings.n8n_dispatch_pending_ttl_seconds,
    )
    if not created:
        _reject_key_reuse(
            operation=operation,
            request_hash=request_hash,
            record_operation=record.operation,
            record_hash=record.request_hash,
        )
        if record.status == "succeeded":
            cached = dict(record.response or {})
            cached["replayed"] = True
            return cached
        if record.status == "failed":
            prior_response = record.response if isinstance(record.response, dict) else {}
            raw_deliveries = prior_response.get("deliveries")
            prior_deliveries = [
                dict(item)
                for item in (raw_deliveries if isinstance(raw_deliveries, list) else [])
                if isinstance(item, dict)
            ]
            await repository.reopen(
                key,
                response={"deliveries": prior_deliveries} if prior_deliveries else None,
            )
            await session.commit()
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="an identical request is already in progress",
            )
    else:
        # Commit the reservation before the network call so concurrent workers
        # see the key as pending.
        await session.commit()

    delivery_by_index: dict[int, dict[str, Any]] = {}
    for index, item in enumerate(
        record.response.get("deliveries", []) if isinstance(record.response, dict) else []
    ):
        if isinstance(item, dict):
            stored_index = item.get("index")
            slot = stored_index if isinstance(stored_index, int) else index
            if 0 <= slot < len(payload.suppliers):
                entry = dict(item)
                entry["index"] = slot
                delivery_by_index[slot] = entry

    def _delivery(
        supplier: Any,
        index: int,
        *,
        status: str,
        error: str | None = None,
        message_id: str | None = None,
        id_key: str = "provider_message_id",
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "index": index,
            "supplier_id": str(supplier.supplier_id) if supplier.supplier_id is not None else None,
            "name": supplier.name,
            "email": str(supplier.email),
            "status": status,
        }
        if error is not None:
            entry["error"] = error
        if message_id is not None:
            entry[id_key] = message_id
        return entry

    def _ordered_deliveries() -> list[dict[str, Any]]:
        return [
            {k: v for k, v in delivery_by_index[index].items() if k != "index"}
            for index in sorted(delivery_by_index)
        ]

    event_id = str(uuid4())
    response: dict[str, Any]
    audit_payload: dict[str, Any] = {
        "idempotency_key": key,
        "event_id": event_id,
        "supplier_count": len(payload.suppliers),
        "tender_item_count": len(tender.items),
        "private_purchase_id": (str(payload.private_purchase_id) if payload.private_purchase_id else None),
    }

    async def _fail_dispatch(
        *,
        transport_name: str,
        detail: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        deliveries = _ordered_deliveries()
        succeeded = [str(item.get("email")) for item in deliveries if item.get("status") == "sent"]
        failed = [str(item.get("email")) for item in deliveries if item.get("status") == "failed"]
        partial = bool(succeeded)
        stored_response: dict[str, Any] = {
            "status": "partial" if partial else "failed",
            "transport": transport_name,
            "recipients": [str(supplier.email) for supplier in payload.suppliers],
            "partial": partial,
            "succeeded": succeeded,
            "failed": failed,
            "deliveries": deliveries,
        }
        if extra:
            stored_response.update(extra)
        await repository.mark_failed(key, detail, response=stored_response)
        await session.commit()
        if partial:
            partial_audit = {
                **audit_payload,
                "transport": transport_name,
                "status": "PARTIAL",
                "partial": True,
                "recipients": stored_response["recipients"],
                "succeeded": succeeded,
                "failed": failed,
                "deliveries": deliveries,
            }
            if extra:
                partial_audit.update(extra)
            try:
                await audit.append(
                    event_type=AuditEventType.RFQ_DISPATCHED,
                    actor=principal.sub,
                    entity_type=audit_entity_type,
                    entity_id=audit_entity_id,
                    payload=partial_audit,
                )
            except AuditServiceError as exc:
                logger.warning("partial RFQ %s dispatch audit append failed: %s", event_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "message": detail,
                "partial": partial,
                "succeeded": succeeded,
                "failed": failed,
                "deliveries": deliveries,
            },
        )

    if transport == "n8n":
        body = build_rfq_payload(
            event_id=event_id,
            tender=tender,
            suppliers=[supplier.model_dump(mode="json") for supplier in payload.suppliers],
            callback_url=n8n.callback_url,
            idempotency_key=key,
            response_deadline=payload.response_deadline,
            notes=payload.notes,
        )
        try:
            result = await n8n.dispatch_rfq(body, idempotency_key=key)
        except N8nError as exc:
            await repository.mark_failed(key, str(exc))
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"n8n RFQ dispatch failed: {exc}",
            ) from exc
        for index, supplier in enumerate(payload.suppliers):
            delivery_by_index[index] = _delivery(
                supplier,
                index,
                status="dispatched",
            )
        response = {
            "status": "dispatched",
            "transport": "n8n",
            "event_id": event_id,
            "idempotency_key": key,
            "webhook_status": result.status_code,
            "n8n_response": result.response,
            "recipients": [str(supplier.email) for supplier in payload.suppliers],
            "deliveries": _ordered_deliveries(),
            "replayed": False,
        }
        audit_payload.update(
            {
                "transport": "n8n",
                "status": "DISPATCHED",
                "recipients": response["recipients"],
                "deliveries": response["deliveries"],
            }
        )
    elif transport == "smtp":
        failures: list[str] = []
        logged_message_ids: list[str] = []
        sender_email = (
            getattr(smtp, "sender_email", None)
            or settings.smtp_from_email
            or settings.smtp_username
            or "smtp@localhost"
        )
        for index, supplier in enumerate(payload.suppliers):
            previous = delivery_by_index.get(index)
            if previous is not None and previous.get("status") == "sent":
                prior_id = previous.get("email_message_id") or previous.get("provider_message_id")
                if isinstance(prior_id, str) and prior_id:
                    logged_message_ids.append(prior_id)
                delivery_by_index[index] = previous
                continue
            try:
                await smtp.send_rfq(
                    str(supplier.email),
                    tender=tender,
                    supplier_name=supplier.name,
                    contact_name=supplier.contact_name,
                    response_deadline=payload.response_deadline,
                    notes=payload.notes,
                )
            except SmtpError as exc:
                failures.append(f"{supplier.email}: {exc}")
                delivery_by_index[index] = _delivery(
                    supplier,
                    index,
                    status="failed",
                    error=str(exc),
                )
                continue
            logged_message_id: str | None = None
            try:
                rfq_message = build_rfq_email(
                    settings=settings,
                    tender=tender,
                    recipient=str(supplier.email),
                    supplier_name=supplier.name,
                    contact_name=supplier.contact_name,
                    sender_email=sender_email,
                    response_deadline=payload.response_deadline,
                    notes=payload.notes,
                )
                logged = await email_accounts.record_outbound_message(
                    from_email=sender_email,
                    from_name=settings.smtp_from_name,
                    to_emails=(str(supplier.email),),
                    subject=str(rfq_message["Subject"]),
                    body_text=rfq_message.get_content(),
                    tender_id=persisted_tender_id,
                    private_purchase_id=payload.private_purchase_id,
                    actor=principal.sub,
                    channel="smtp",
                )
                logged_message_id = str(logged.provider_message_id)
                logged_message_ids.append(logged_message_id)
            except Exception as exc:  # the SMTP delivery already succeeded
                logger.warning(
                    "SMTP RFQ to %s sent but outbound message copy could not be stored: %s",
                    supplier.email,
                    exc,
                )
            delivery_by_index[index] = _delivery(
                supplier,
                index,
                status="sent",
                message_id=logged_message_id,
                id_key="email_message_id",
            )
        if failures:
            detail = "SMTP RFQ dispatch failed for " + "; ".join(failures[:10])
            if len(failures) > 10:
                detail += f"; and {len(failures) - 10} more recipient(s)"
            await _fail_dispatch(
                transport_name="smtp",
                detail=detail,
                extra={"email_message_ids": logged_message_ids},
            )
        response = {
            "status": "sent",
            "dispatch_status": "SENT",
            "transport": "smtp",
            "event_id": event_id,
            "idempotency_key": key,
            "recipient_count": len(payload.suppliers),
            "recipients": [str(supplier.email) for supplier in payload.suppliers],
            "email_message_ids": logged_message_ids,
            "deliveries": _ordered_deliveries(),
            "replayed": False,
        }
        audit_payload.update(
            {
                "transport": "smtp",
                "status": "SENT",
                "recipients": response["recipients"],
                "email_message_ids": logged_message_ids,
                "deliveries": response["deliveries"],
            }
        )
    else:
        failures = []
        sent_messages: list[str] = []
        for index, supplier in enumerate(payload.suppliers):
            previous = delivery_by_index.get(index)
            if previous is not None and previous.get("status") == "sent":
                prior_id = previous.get("provider_message_id")
                if isinstance(prior_id, str) and prior_id:
                    sent_messages.append(prior_id)
                delivery_by_index[index] = previous
                continue
            try:
                message = build_rfq_email(
                    settings=settings,
                    tender=tender,
                    recipient=str(supplier.email),
                    supplier_name=supplier.name,
                    contact_name=supplier.contact_name,
                    sender_email=zoho_account.email_address,
                    reply_to_email=zoho_account.email_address,
                    response_deadline=payload.response_deadline,
                    notes=payload.notes,
                )
                subject = str(message["Subject"])
                body_text = message.get_content()
                sent = await email_accounts.send_message(
                    zoho_account.id,
                    to_emails=(str(supplier.email),),
                    subject=subject,
                    body_text=body_text,
                    actor=principal.sub,
                    tender_id=persisted_tender_id,
                )
                sent_messages.append(sent.provider_message_id)
                delivery_by_index[index] = _delivery(
                    supplier,
                    index,
                    status="sent",
                    message_id=sent.provider_message_id,
                )
            except EmailAccountServiceError as exc:
                failures.append(f"{supplier.email}: {exc}")
                delivery_by_index[index] = _delivery(
                    supplier,
                    index,
                    status="failed",
                    error=str(exc),
                )
        if failures:
            detail = "Zoho OAuth RFQ dispatch failed for " + "; ".join(failures[:10])
            if len(failures) > 10:
                detail += f"; and {len(failures) - 10} more recipient(s)"
            await _fail_dispatch(
                transport_name="zoho_oauth",
                detail=detail,
                extra={"provider_message_ids": sent_messages},
            )
        response = {
            "status": "sent",
            "dispatch_status": "SENT",
            "transport": "zoho_oauth",
            "event_id": event_id,
            "idempotency_key": key,
            "recipient_count": len(payload.suppliers),
            "recipients": [str(supplier.email) for supplier in payload.suppliers],
            "provider_message_ids": sent_messages,
            "deliveries": _ordered_deliveries(),
            "replayed": False,
        }
        audit_payload.update(
            {
                "transport": "zoho_oauth",
                "status": "SENT",
                "recipients": response["recipients"],
                "provider_message_ids": sent_messages,
                "deliveries": response["deliveries"],
            }
        )

    await repository.mark_succeeded(key, response)
    await session.commit()

    try:
        await audit.append(
            event_type=AuditEventType.RFQ_DISPATCHED,
            actor=principal.sub,
            entity_type=audit_entity_type,
            entity_id=audit_entity_id,
            payload=audit_payload,
        )
    except AuditServiceError as exc:  # the dispatch is already gone; do not retry it here
        logger.warning("RFQ %s dispatched but audit append failed: %s", event_id, exc)
        response["audit_recorded"] = False
    else:
        response["audit_recorded"] = True
    return response


@router.post("/n8n/supplier-quotes")
async def ingest_supplier_quotes(
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    n8n: N8nClient = Depends(get_n8n_client),
    repository: IntegrationRepository = Depends(get_integration_repository),
    quotes: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    audit: AuditService = Depends(get_audit_service),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Verify an n8n callback, then persist supplier quotes idempotently."""

    raw = await request.body()
    try:
        n8n.verify_callback(raw, request.headers)
    except N8nConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except N8nSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    key = _require_idempotency_key(idempotency_key)
    try:
        payload = SupplierQuoteCallbackPayload.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(include_url=False),
        ) from exc

    try:
        parsed_quotes = parse_supplier_quotes(payload.quotes)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(include_url=False),
        ) from exc

    request_hash = hashlib.sha256(raw).hexdigest()
    record, created = await repository.reserve(
        key=key,
        operation=_QUOTE_INGEST_OPERATION,
        request_hash=request_hash,
    )
    if not created:
        _reject_key_reuse(
            operation=_QUOTE_INGEST_OPERATION,
            request_hash=request_hash,
            record_operation=record.operation,
            record_hash=record.request_hash,
        )
        if record.status == "succeeded":
            cached = dict(record.response or {})
            cached["duplicate"] = True
            return cached
        if record.status == "failed":
            await repository.reopen(key)
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="an identical callback is already in progress",
            )

    stored_quotes = []
    try:
        for quote in parsed_quotes:
            stored_quotes.append(await quotes.save(quote))
        await session.flush()
        response: dict[str, Any] = {
            "status": "received",
            "event_id": payload.event_id,
            "idempotency_key": key,
            "quote_ids": [str(stored.quote_id) for stored in stored_quotes],
            "created": [stored.created for stored in stored_quotes],
            "duplicate": False,
        }
        await repository.mark_succeeded(key, response)
        await audit.append(
            event_type=AuditEventType.SUPPLIER_QUOTE_INGESTED,
            actor="n8n",
            entity_type="supplier_quote",
            entity_id=str(stored_quotes[0].quote_id),
            payload={
                "idempotency_key": key,
                "event_id": payload.event_id,
                "quote_ids": response["quote_ids"],
                "created": response["created"],
            },
            commit=False,
        )
        await session.commit()
    except (SupplierQuoteRepositoryError, IntegrityError) as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"supplier quote ingestion failed: {exc}",
        ) from exc
    except AuditServiceError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc

    return response
