"""OAuth-connected Zoho Mail accounts, sync and send endpoints."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse, Response

from src.api.deps import (
    get_app_settings,
    get_email_account_repository,
    get_email_account_service,
    get_email_message_repository,
    get_email_oauth_state_store,
    get_tender_repository,
    require_roles,
)
from src.api.schemas import EmailLinkPayload, EmailSendPayload
from src.api.security import Principal, Role
from src.config import Settings
from src.models.enums import EmailDirection
from src.repositories.email_repository import (
    EmailAccountRepository,
    EmailMessageRepository,
)
from src.repositories.tender_repository import TenderRepository
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailAttachmentBlocked,
    EmailAttachmentUnavailable,
    EmailLinkError,
    EmailNotFoundError,
    EmailReauthRequired,
    EmailReparseError,
)
from src.services.email_oauth import (
    ZOHO_SCOPES,
    EmailOAuthStateError,
    EmailOAuthStateStore,
    ZohoOAuthError,
    build_state_nonce,
    verify_oauth_state,
)

__all__ = ["router"]

router = APIRouter(prefix="/email-accounts", tags=["email-accounts"])

_DIRECTION = Literal["inbound", "outbound"]


def _is_sales_only(principal: Principal) -> bool:
    return principal.has_any((Role.SALES,)) and not principal.has_any(
        (Role.ADMIN, Role.VIEWER, Role.APPROVER)
    )


def _ensure_tender_access(tender: Any, principal: Principal) -> None:
    if _is_sales_only(principal) and tender.owner is not None and tender.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only access email messages for their own tenders",
        )


async def _ensure_message_access(
    message_id: UUID,
    principal: Principal,
    messages: EmailMessageRepository,
    tenders: TenderRepository,
) -> None:
    """Apply tender-owner RBAC to the tender currently linked to a message."""

    if not _is_sales_only(principal):
        return
    row = await messages.get(message_id)
    if row is None:
        return
    tender_id = getattr(row, "matched_tender_id", None)
    if tender_id is None:
        return
    stored = await tenders.get(tender_id)
    if stored is not None:
        _ensure_tender_access(stored.tender, principal)


async def _ensure_target_tender_access(
    tender_id: UUID | None,
    principal: Principal,
    tenders: TenderRepository,
) -> None:
    if tender_id is None or not _is_sales_only(principal):
        return
    stored = await tenders.get(tender_id)
    if stored is not None:
        _ensure_tender_access(stored.tender, principal)


def _callback_redirect(settings: Settings, query: str) -> RedirectResponse:
    base = settings.frontend_base_url.rstrip("/")
    return RedirectResponse(f"{base}/email-accounts?{query}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("")
async def list_email_accounts(
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)),
    settings: Settings = Depends(get_app_settings),
    accounts: EmailAccountRepository = Depends(get_email_account_repository),
) -> dict[str, Any]:
    del principal
    rows = await accounts.list_accounts()
    counts = await accounts.message_counts()
    return {
        "oauth_configured": settings.zoho_oauth_configured,
        "provider": "zoho_mail",
        "region_domain": "eu",
        "accounts_domain": settings.zoho_accounts_domain,
        "mail_api_base": settings.zoho_mail_api_base,
        "redirect_uri": settings.zoho_oauth_redirect_uri,
        "scopes": list(ZOHO_SCOPES),
        "accounts": [row.as_dict(message_count=counts.get(row.id, 0)) for row in rows],
    }


@router.post("/zoho/authorize")
async def authorize_zoho(
    settings: Settings = Depends(get_app_settings),
    state_store: EmailOAuthStateStore = Depends(get_email_oauth_state_store),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    if not settings.zoho_oauth_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=("Zoho OAuth is not configured. Set ZOHO_OAUTH_CLIENT_ID and ZOHO_OAUTH_CLIENT_SECRET."),
        )
    nonce, signed_state = build_state_nonce(settings)
    await state_store.set(
        nonce,
        {"actor": principal.sub},
        ttl_seconds=settings.email_oauth_state_ttl_seconds,
    )
    from src.services.email_oauth import ZohoOAuthClient

    oauth = ZohoOAuthClient(settings)
    try:
        url = oauth.authorization_url(signed_state)
    finally:
        await oauth.close()
    return {
        "authorization_url": url,
        "state": signed_state,
        "expires_in": settings.email_oauth_state_ttl_seconds,
        "scopes": list(ZOHO_SCOPES),
        "region_domain": "eu",
    }


@router.get("/zoho/callback")
async def zoho_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    settings: Settings = Depends(get_app_settings),
    state_store: EmailOAuthStateStore = Depends(get_email_oauth_state_store),
    service: EmailAccountService = Depends(get_email_account_service),
) -> RedirectResponse:
    if error:
        return _callback_redirect(settings, f"error={quote(error[:120])}")
    if not state or not code:
        return _callback_redirect(settings, "error=missing_oauth_parameters")
    try:
        nonce = verify_oauth_state(state, settings)
    except EmailOAuthStateError:
        return _callback_redirect(settings, "error=invalid_oauth_state")
    payload = await state_store.pop(nonce)
    if payload is None:
        return _callback_redirect(settings, "error=expired_or_replayed_oauth_state")
    actor = str(payload.get("actor") or "unknown")
    try:
        await service.connect_code(code, actor=actor, region_domain="eu")
    except (EmailAccountServiceError, ZohoOAuthError) as exc:
        return _callback_redirect(settings, f"error={quote(str(exc)[:180])}")
    return _callback_redirect(settings, "connected=1")


@router.get("/messages")
async def list_email_messages(
    account_id: UUID | None = Query(default=None),
    tender_id: UUID | None = Query(default=None),
    direction: _DIRECTION | None = Query(default=None),
    supplier_replies: bool = Query(default=False),
    linked: bool = Query(default=False),
    unlinked: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)),
    messages: EmailMessageRepository = Depends(get_email_message_repository),
) -> dict[str, Any]:
    owner_scope = principal.sub if _is_sales_only(principal) else None
    direction_value = EmailDirection(direction) if direction else None
    rows = await messages.list_messages(
        account_id=account_id,
        tender_id=tender_id,
        direction=direction_value,
        supplier_replies=supplier_replies,
        linked_only=linked,
        unlinked_only=unlinked,
        owner=owner_scope,
        limit=limit,
        offset=offset,
    )
    count = await messages.count_messages(
        account_id=account_id,
        tender_id=tender_id,
        direction=direction_value,
        supplier_replies=supplier_replies,
        linked_only=linked,
        unlinked_only=unlinked,
        owner=owner_scope,
    )
    return {
        "messages": [row.as_dict() for row in rows],
        "count": count,
        "limit": limit,
        "offset": offset,
    }


@router.post("/messages/{message_id}/read")
async def mark_email_message_read(
    message_id: UUID,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)),
    messages: EmailMessageRepository = Depends(get_email_message_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
) -> dict[str, Any]:
    """Mark one linked supplier reply as reviewed for the notifications count."""

    await _ensure_message_access(message_id, principal, messages, tenders)
    row = await messages.mark_read(message_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="email message not found",
        )
    return {"id": str(row.id), "is_unread": row.is_unread}


@router.get("/sync-status")
async def email_sync_status(
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)),
    accounts: EmailAccountRepository = Depends(get_email_account_repository),
) -> dict[str, Any]:
    del principal
    rows = await accounts.list_accounts()
    return {
        "sync_due_after_seconds": 120,
        "accounts": [
            {
                "id": str(row.id),
                "email_address": row.email_address,
                "status": row.status,
                "last_synced_at": (
                    row.last_synced_at.isoformat() if row.last_synced_at is not None else None
                ),
            }
            for row in rows
        ],
    }


@router.post("/messages/{message_id}/reparse")
async def reparse_email_message(
    message_id: UUID,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: EmailAccountService = Depends(get_email_account_service),
    messages: EmailMessageRepository = Depends(get_email_message_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
) -> dict[str, Any]:
    await _ensure_message_access(message_id, principal, messages, tenders)
    try:
        outcome = await service.reparse_message(
            message_id,
            actor=principal.sub,
        )
        message, supplier_quote_created, extracted = outcome
        updated = bool(getattr(outcome, "updated", True))
        skipped_reason = getattr(outcome, "skipped_reason", None)
        warning = getattr(outcome, "warning", None)
    except EmailNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (EmailReparseError, EmailLinkError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except EmailAccountServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {
        "status": "extracted" if extracted else "no_quote_found",
        "supplier_quote_created": supplier_quote_created,
        "supplier_quote_updated": updated,
        "updated": updated,
        "skipped_reason": skipped_reason,
        "warning": warning,
        "supplier_quote_id": str(message.supplier_quote_id) if message.supplier_quote_id else None,
        "draft_offer_created": False,
        "message": message.as_dict(),
    }


@router.post("/messages/{message_id}/link")
async def link_email_message(
    message_id: UUID,
    payload: EmailLinkPayload,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: EmailAccountService = Depends(get_email_account_service),
    tenders: TenderRepository = Depends(get_tender_repository),
    messages: EmailMessageRepository = Depends(get_email_message_repository),
) -> dict[str, Any]:
    """Link an unlinked inbound supplier reply to a tender and parse its quote."""

    await _ensure_message_access(message_id, principal, messages, tenders)
    await _ensure_target_tender_access(payload.tender_id, principal, tenders)
    try:
        outcome = await service.link_message_to_tender(
            message_id,
            tender_id=payload.tender_id,
            actor=principal.sub,
        )
        message, supplier_quote_created, extracted = outcome
        updated = bool(getattr(outcome, "updated", True))
        skipped_reason = getattr(outcome, "skipped_reason", None)
        warning = getattr(outcome, "warning", None)
    except EmailNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except EmailLinkError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except EmailAccountServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {
        "status": "extracted" if extracted else "no_quote_found",
        "supplier_quote_created": supplier_quote_created,
        "supplier_quote_updated": updated,
        "updated": updated,
        "skipped_reason": skipped_reason,
        "warning": warning,
        "supplier_quote_id": str(message.supplier_quote_id) if message.supplier_quote_id else None,
        "draft_offer_created": False,
        "tender_id": str(payload.tender_id),
        "message": message.as_dict(),
    }


@router.get("/messages/{message_id}/attachments/{attachment_id}")
async def download_email_attachment(
    message_id: UUID,
    attachment_id: str,
    download: bool = Query(default=False),
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)),
    service: EmailAccountService = Depends(get_email_account_service),
    messages: EmailMessageRepository = Depends(get_email_message_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
) -> Response:
    """Stream one attachment inline (viewer) or as a download, after a clean scan."""

    await _ensure_message_access(message_id, principal, messages, tenders)
    try:
        attachment = await service.attachment_bytes(
            message_id,
            attachment_id,
            actor=principal.sub,
            download=download,
        )
    except EmailNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except EmailAttachmentUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except EmailAttachmentBlocked as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except EmailAccountServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    disposition = "attachment" if download else "inline"
    safe_name = attachment.filename.replace('"', "'").replace("\r", " ").replace("\n", " ")
    encoded = quote(attachment.filename, safe="")
    return Response(
        content=attachment.data,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": (f"{disposition}; filename=\"{safe_name}\"; filename*=UTF-8''{encoded}"),
            "Content-Length": str(len(attachment.data)),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/{account_id}/sync")
async def sync_email_account(
    account_id: UUID,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    try:
        result = await service.sync_account(account_id, actor=principal.sub)
    except EmailNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except EmailReauthRequired as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Zoho Mail re-authentication required: {exc}",
        ) from exc
    except EmailAccountServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return result.as_dict()


@router.post("/{account_id}/send")
async def send_email(
    account_id: UUID,
    payload: EmailSendPayload,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: EmailAccountService = Depends(get_email_account_service),
    messages: EmailMessageRepository = Depends(get_email_message_repository),
    tenders: TenderRepository = Depends(get_tender_repository),
) -> dict[str, Any]:
    if payload.reply_to_message_id is not None:
        await _ensure_message_access(payload.reply_to_message_id, principal, messages, tenders)
    await _ensure_target_tender_access(payload.tender_id, principal, tenders)
    try:
        message = await service.send_message(
            account_id,
            to_emails=tuple(str(email) for email in payload.to_emails),
            cc_emails=tuple(str(email) for email in payload.cc_emails),
            subject=payload.subject,
            body_text=payload.body_text,
            actor=principal.sub,
            reply_to_message_id=payload.reply_to_message_id,
            tender_id=payload.tender_id,
        )
    except EmailNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except EmailReauthRequired as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Zoho Mail re-authentication required: {exc}",
        ) from exc
    except EmailAccountServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {"status": "sent", "message": message.as_dict()}


@router.delete("/{account_id}")
async def disconnect_email_account(
    account_id: UUID,
    principal: Principal = Depends(require_roles(Role.ADMIN)),
    service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    try:
        account = await service.disconnect(account_id, actor=principal.sub)
    except EmailNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"status": "disconnected", "account": account.as_dict()}
