"""Connected mailbox orchestration: OAuth connect, sync, send and linking."""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from bs4 import BeautifulSoup
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.models.enums import (
    AuditEventType,
    EmailAccountStatus,
    EmailDirection,
    EmailProvider,
)
from src.models.orm import ConnectedEmailAccount, Supplier, SupplierContact, Tender
from src.repositories.email_repository import (
    ConnectedEmailAccountView,
    EmailAccountRepository,
    EmailMessageRepository,
    EmailMessageView,
)
from src.services.audit_service import AuditService, AuditServiceError
from src.services.email_oauth import (
    EmailTokenCipher,
    ZohoAccount,
    ZohoMailClient,
    ZohoMailError,
    ZohoMessageContent,
    ZohoMessageSummary,
    ZohoOAuthClient,
    ZohoOAuthError,
    is_expiring,
)

__all__ = [
    "EmailAccountService",
    "EmailAccountServiceError",
    "EmailNotFoundError",
    "EmailReauthRequired",
    "EmailSyncResult",
    "EmailLinker",
]

logger = logging.getLogger("yasmina.email_accounts")


class EmailAccountServiceError(RuntimeError):
    """Base error for mailbox operations."""


class EmailNotFoundError(EmailAccountServiceError):
    """Raised when an account/message does not exist."""


class EmailReauthRequired(EmailAccountServiceError):
    """Raised when Zoho rejects a refresh token."""


@dataclass(frozen=True, slots=True)
class EmailSyncResult:
    account_id: UUID
    fetched: int
    stored: int
    supplier_linked: int
    tender_linked: int
    last_received_at: datetime | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "account_id": str(self.account_id),
            "fetched": self.fetched,
            "stored": self.stored,
            "supplier_linked": self.supplier_linked,
            "tender_linked": self.tender_linked,
            "last_received_at": (self.last_received_at.isoformat() if self.last_received_at else None),
        }


def strip_html(value: str | None) -> str:
    if not value:
        return ""
    soup = BeautifulSoup(value, "html.parser")
    for node in soup(["script", "style", "noscript"]):
        node.decompose()
    text = soup.get_text("\n", strip=True)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())[:200_000]


def _split_subject(subject: str) -> str:
    lowered = subject.casefold()
    for prefix in ("re:", "aw:", "fw:", "fwd:", "antwort:"):
        if lowered.startswith(prefix):
            return subject[len(prefix) :].strip()
    return subject


class EmailLinker:
    """Deterministic supplier/tender linking for synced or sent messages."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def supplier_for(self, emails: tuple[str, ...]) -> UUID | None:
        normalized = {email.strip().casefold() for email in emails if "@" in email}
        if not normalized:
            return None
        exact = await self.session.execute(
            select(Supplier.id)
            .outerjoin(SupplierContact, SupplierContact.supplier_id == Supplier.id)
            .where(
                or_(
                    func.lower(Supplier.email).in_(normalized),
                    func.lower(SupplierContact.email).in_(normalized),
                )
            )
            .limit(1)
        )
        match = exact.scalars().first()
        if match is not None:
            return match
        domains = {email.rsplit("@", 1)[1] for email in normalized}
        patterns = [f"%@{domain}" for domain in domains]
        by_domain = await self.session.execute(
            select(Supplier.id)
            .outerjoin(SupplierContact, SupplierContact.supplier_id == Supplier.id)
            .where(
                or_(
                    *(func.lower(Supplier.email).like(pattern) for pattern in patterns),
                    *(func.lower(SupplierContact.email).like(pattern) for pattern in patterns),
                )
            )
            .limit(1)
        )
        return by_domain.scalars().first()

    async def tender_for(
        self,
        *,
        subject: str,
        body: str,
        thread_id: str | None = None,
        account_id: UUID | None = None,
        explicit_tender_id: UUID | None = None,
    ) -> UUID | None:
        if explicit_tender_id is not None:
            exists = await self.session.get(Tender, explicit_tender_id)
            if exists is not None:
                return explicit_tender_id
        if thread_id and account_id:
            prior = await EmailMessageRepository(self.session).latest_tender_for_thread(
                account_id,
                thread_id,
            )
            if prior is not None:
                return prior
        haystack = f"{subject}\n{_split_subject(subject)}\n{body}".casefold()
        rows = (await self.session.execute(select(Tender.id, Tender.tender_number))).all()
        best: tuple[int, UUID] | None = None
        for tender_id, tender_number in rows:
            needle = str(tender_number).casefold()
            if needle and needle in haystack:
                candidate = (len(needle), tender_id)
                if best is None or candidate[0] > best[0]:
                    best = candidate
        return best[1] if best is not None else None

    async def link(
        self,
        *,
        emails: tuple[str, ...],
        subject: str,
        body: str,
        thread_id: str | None,
        account_id: UUID,
        explicit_tender_id: UUID | None = None,
    ) -> tuple[UUID | None, UUID | None]:
        supplier_id = await self.supplier_for(emails)
        tender_id = await self.tender_for(
            subject=subject,
            body=body,
            thread_id=thread_id,
            account_id=account_id,
            explicit_tender_id=explicit_tender_id,
        )
        return supplier_id, tender_id


class EmailAccountService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        oauth: ZohoOAuthClient,
        mail: ZohoMailClient,
        cipher: EmailTokenCipher | None = None,
        audit: AuditService | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.oauth = oauth
        self.mail = mail
        self.cipher = cipher or EmailTokenCipher.from_settings(settings)
        self.audit = audit or AuditService(session)
        self.accounts = EmailAccountRepository(session)
        self.messages = EmailMessageRepository(session)

    @property
    def configured(self) -> bool:
        return self.settings.zoho_oauth_configured

    async def default_account(self) -> ConnectedEmailAccount:
        account = await self.accounts.get_default_active()
        if account is None:
            raise EmailNotFoundError("no active default Zoho Mail account is connected")
        return account

    async def connect_code(
        self,
        code: str,
        *,
        actor: str,
        region_domain: str = "eu",
    ) -> ConnectedEmailAccountView:
        if not self.configured:
            raise EmailAccountServiceError("Zoho OAuth is not configured")
        token = await self.oauth.exchange_code(code)
        accounts = await self.mail.accounts(token.access_token)
        account = self._pick_account(accounts)
        if account is None:
            raise EmailAccountServiceError("Zoho Mail returned no mailbox account")
        if not token.refresh_token:
            raise EmailAccountServiceError(
                "Zoho did not return a refresh token; revoke Yasmina access and reconnect with consent"
            )
        stored = await self.accounts.upsert_connected(
            email_address=account.email_address,
            display_name=account.display_name,
            provider_account_id=account.account_id,
            scopes=token.scopes,
            encrypted_access_token=self.cipher.encrypt(token.access_token),
            encrypted_refresh_token=self.cipher.encrypt(token.refresh_token),
            token_expires_at=token.expires_at,
            connected_by=actor,
            region_domain=region_domain,
        )
        await self._audit(
            AuditEventType.EMAIL_ACCOUNT_CONNECTED,
            actor=actor,
            entity_id=str(stored.id),
            payload={
                "provider": EmailProvider.ZOHO_MAIL.value,
                "email_address": stored.email_address,
                "region_domain": stored.region_domain,
                "scopes": list(stored.scopes or ()),
            },
        )
        return self._view(stored)

    @staticmethod
    def _pick_account(accounts: list[ZohoAccount]) -> ZohoAccount | None:
        for account in accounts:
            if account.email_address.casefold() == "sales@oneeuro.net":
                return account
        return accounts[0] if accounts else None

    @staticmethod
    def _view(row: ConnectedEmailAccount) -> ConnectedEmailAccountView:
        from src.repositories.email_repository import _account_view

        return _account_view(row)

    async def _audit(
        self,
        event: AuditEventType,
        *,
        actor: str,
        entity_id: str,
        payload: dict[str, Any],
    ) -> None:
        try:
            await self.audit.append(
                event_type=event,
                actor=actor,
                entity_type="connected_email_account",
                entity_id=entity_id,
                payload=payload,
            )
        except AuditServiceError:
            await self.session.rollback()
            logger.warning("email account audit append failed", exc_info=True)

    async def access_token(self, account: ConnectedEmailAccount, *, actor: str) -> str:
        encrypted = account.encrypted_access_token
        try:
            access = self.cipher.decrypt(encrypted)
        except ValueError as exc:
            await self.accounts.mark_reauth_required(account.id, "stored access token is invalid")
            raise EmailReauthRequired("stored access token is invalid") from exc
        if not is_expiring(account.token_expires_at):
            return access
        if not account.encrypted_refresh_token:
            await self.accounts.mark_reauth_required(account.id, "refresh token is missing")
            raise EmailReauthRequired("refresh token is missing")
        try:
            refresh = self.cipher.decrypt(account.encrypted_refresh_token)
        except ValueError as exc:
            await self.accounts.mark_reauth_required(account.id, "stored refresh token is invalid")
            raise EmailReauthRequired("stored refresh token is invalid") from exc
        try:
            token = await self.oauth.refresh(refresh)
        except ZohoOAuthError as exc:
            await self.accounts.mark_reauth_required(account.id, str(exc))
            await self._audit(
                AuditEventType.EMAIL_ACCOUNT_REAUTH_REQUIRED,
                actor=actor,
                entity_id=str(account.id),
                payload={"email_address": account.email_address, "error": str(exc)[:500]},
            )
            raise EmailReauthRequired(str(exc)) from exc
        await self.accounts.update_tokens(
            account.id,
            encrypted_access_token=self.cipher.encrypt(token.access_token),
            encrypted_refresh_token=(
                self.cipher.encrypt(token.refresh_token) if token.refresh_token else None
            ),
            token_expires_at=token.expires_at,
            scopes=token.scopes,
        )
        return token.access_token

    async def sync_account(
        self,
        account_id: UUID,
        *,
        actor: str = "email_sync",
    ) -> EmailSyncResult:
        account = await self.accounts.get(account_id)
        if account is None:
            raise EmailNotFoundError("connected email account not found")
        if account.status is EmailAccountStatus.DISCONNECTED:
            raise EmailAccountServiceError("connected email account is disconnected")
        if not account.provider_account_id:
            raise EmailAccountServiceError("connected account is missing the Zoho accountId")
        token = await self.access_token(account, actor=actor)
        linker = EmailLinker(self.session)
        folders = await self.mail.folders(token, account.provider_account_id)
        if folders:
            selected_folders = [
                folder
                for folder in folders
                if "inbox" in f"{folder.name} {folder.folder_type}".casefold()
                or "sent" in f"{folder.name} {folder.folder_type}".casefold()
            ]
            folders = selected_folders or folders
        if not folders:
            folders = [None]  # type: ignore[list-item]
        cursor = self._cursor(account.sync_cursor)
        max_messages = self.settings.email_sync_max_messages
        page_size = self.settings.email_sync_page_size
        fetched = 0
        stored = 0
        supplier_links = 0
        tender_links = 0
        last_received = cursor
        seen: set[str] = set()
        for folder in folders:
            if fetched >= max_messages:
                break
            direction = self._folder_direction(folder)
            start = 1
            while fetched < max_messages:
                batch = await self.mail.messages(
                    token,
                    account.provider_account_id,
                    folder_id=folder.folder_id if folder is not None else None,
                    limit=min(page_size, max_messages - fetched),
                    start=start,
                )
                if not batch:
                    break
                for summary in batch:
                    if summary.message_id in seen:
                        continue
                    seen.add(summary.message_id)
                    if cursor is not None and summary.received_at <= cursor:
                        continue
                    fetched += 1
                    content = await self._content(token, account, summary)
                    body = content.text or strip_html(content.html) or summary.summary
                    subject = summary.subject or content.subject or "(no subject)"
                    emails = tuple(
                        dict.fromkeys(
                            (
                                summary.from_email,
                                *summary.to_emails,
                                *summary.cc_emails,
                            )
                        )
                    )
                    supplier_id, tender_id = await linker.link(
                        emails=emails,
                        subject=subject,
                        body=body,
                        thread_id=summary.thread_id,
                        account_id=account.id,
                    )
                    if supplier_id is not None:
                        supplier_links += 1
                    if tender_id is not None:
                        tender_links += 1
                    await self.messages.upsert_message(
                        account_id=account.id,
                        provider_message_id=summary.message_id,
                        provider_thread_id=summary.thread_id,
                        folder_id=summary.folder_id,
                        direction=direction,
                        from_email=summary.from_email,
                        from_name=summary.from_name,
                        to_emails=summary.to_emails,
                        cc_emails=summary.cc_emails,
                        subject=subject,
                        snippet=summary.summary or body[:280],
                        body_text=body,
                        received_at=summary.received_at,
                        is_unread=summary.is_unread,
                        has_attachments=summary.has_attachments,
                        matched_supplier_id=supplier_id,
                        matched_tender_id=tender_id,
                    )
                    stored += 1
                    if last_received is None or summary.received_at > last_received:
                        last_received = summary.received_at
                start += len(batch)
                if len(batch) < page_size:
                    break
        synced_at = datetime.now(UTC)
        await self.accounts.mark_synced(
            account.id,
            synced_at=synced_at,
            cursor=last_received.isoformat() if last_received else None,
        )
        await self._audit(
            AuditEventType.EMAIL_SYNCED,
            actor=actor,
            entity_id=str(account.id),
            payload={
                "email_address": account.email_address,
                "fetched": fetched,
                "stored": stored,
                "supplier_linked": supplier_links,
                "tender_linked": tender_links,
                "last_received_at": last_received.isoformat() if last_received else None,
            },
        )
        return EmailSyncResult(
            account_id=account.id,
            fetched=fetched,
            stored=stored,
            supplier_linked=supplier_links,
            tender_linked=tender_links,
            last_received_at=last_received,
        )

    @staticmethod
    def _cursor(raw: str | None) -> datetime | None:
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return value.astimezone(UTC)
        except ValueError:
            return None

    @staticmethod
    def _folder_direction(folder: Any) -> EmailDirection:
        if folder is None:
            return EmailDirection.INBOUND
        label = f"{getattr(folder, 'name', '')} {getattr(folder, 'folder_type', '')}".casefold()
        return EmailDirection.OUTBOUND if "sent" in label else EmailDirection.INBOUND

    async def _content(
        self,
        token: str,
        account: ConnectedEmailAccount,
        summary: ZohoMessageSummary,
    ) -> ZohoMessageContent:
        try:
            return await self.mail.message_content(
                token,
                account.provider_account_id or "",
                summary.message_id,
            )
        except ZohoMailError:
            return ZohoMessageContent(
                message_id=summary.message_id,
                html=None,
                text=summary.summary or None,
                subject=summary.subject or None,
            )

    async def send_message(
        self,
        account_id: UUID,
        *,
        to_emails: tuple[str, ...],
        cc_emails: tuple[str, ...] = (),
        subject: str,
        body_text: str,
        actor: str,
        reply_to_message_id: UUID | None = None,
        tender_id: UUID | None = None,
    ) -> EmailMessageView:
        account = await self.accounts.get(account_id)
        if account is None:
            raise EmailNotFoundError("connected email account not found")
        if not account.provider_account_id:
            raise EmailAccountServiceError("connected account is missing the Zoho accountId")
        token = await self.access_token(account, actor=actor)
        reply_target = None
        if reply_to_message_id is not None:
            reply_target = await self.messages.get(reply_to_message_id)
            if reply_target is None or reply_target.account_id != account.id:
                raise EmailNotFoundError("reply target message not found")
        clean_subject = subject.strip() or "(no subject)"
        content_html = "<p>" + html.escape(body_text).replace("\n", "<br>") + "</p>"
        target_tender = tender_id or (reply_target.matched_tender_id if reply_target else None)
        try:
            if reply_target is not None:
                sent = await self.mail.reply(
                    token,
                    account.provider_account_id,
                    reply_target.provider_message_id,
                    from_address=account.email_address,
                    to_address=",".join(to_emails),
                    cc_address=",".join(cc_emails) or None,
                    subject=clean_subject,
                    content=content_html,
                )
            else:
                sent = await self.mail.send(
                    token,
                    account.provider_account_id,
                    from_address=account.email_address,
                    to_address=",".join(to_emails),
                    cc_address=",".join(cc_emails) or None,
                    subject=clean_subject,
                    content=content_html,
                )
        except ZohoMailError as exc:
            await self.accounts.mark_error(account.id, str(exc))
            raise EmailAccountServiceError(f"Zoho Mail send failed: {exc}") from exc
        provider_message_id = str(
            sent.get("messageId") or sent.get("message_id") or sent.get("id") or f"local:{uuid4()}"
        )
        thread_id = (
            str(sent.get("threadId") or sent.get("thread_id") or reply_target.provider_thread_id)
            if (sent.get("threadId") or sent.get("thread_id") or reply_target)
            else None
        )
        linker = EmailLinker(self.session)
        supplier_id = await linker.supplier_for(to_emails)
        linked_tender = await linker.tender_for(
            subject=clean_subject,
            body=body_text,
            thread_id=thread_id,
            account_id=account.id,
            explicit_tender_id=target_tender,
        )
        row = await self.messages.upsert_message(
            account_id=account.id,
            provider_message_id=provider_message_id,
            provider_thread_id=thread_id,
            folder_id=reply_target.folder_id if reply_target else "sent",
            direction=EmailDirection.OUTBOUND,
            from_email=account.email_address,
            from_name=account.display_name,
            to_emails=to_emails,
            cc_emails=cc_emails,
            subject=clean_subject,
            snippet=body_text[:280],
            body_text=body_text,
            received_at=datetime.now(UTC),
            is_unread=False,
            has_attachments=False,
            matched_supplier_id=supplier_id,
            matched_tender_id=linked_tender,
        )
        await self._audit(
            AuditEventType.EMAIL_SENT,
            actor=actor,
            entity_id=str(row.id),
            payload={
                "account_id": str(account.id),
                "email_address": account.email_address,
                "to": list(to_emails),
                "subject": clean_subject[:500],
                "tender_id": str(linked_tender) if linked_tender else None,
                "message_id": provider_message_id,
                "reply": reply_target is not None,
            },
        )
        messages = await self.messages.list_messages(message_id=row.id, limit=1)
        return messages[0] if messages else self._fallback_view(row)

    @staticmethod
    def _fallback_view(row: Any) -> EmailMessageView:
        return EmailMessageView(
            id=row.id,
            account_id=row.account_id,
            provider_message_id=row.provider_message_id,
            provider_thread_id=row.provider_thread_id,
            folder_id=row.folder_id,
            direction=row.direction.value,
            from_email=row.from_email,
            from_name=row.from_name,
            to_emails=tuple(row.to_emails or ()),
            cc_emails=tuple(row.cc_emails or ()),
            subject=row.subject,
            snippet=row.snippet,
            body_text=row.body_text,
            received_at=row.received_at,
            is_unread=row.is_unread,
            has_attachments=row.has_attachments,
            matched_supplier_id=row.matched_supplier_id,
            matched_supplier_name=None,
            matched_tender_id=row.matched_tender_id,
            matched_tender_number=None,
            created_at=row.created_at,
        )

    async def disconnect(self, account_id: UUID, *, actor: str) -> ConnectedEmailAccountView:
        account = await self.accounts.get(account_id)
        if account is None:
            raise EmailNotFoundError("connected email account not found")
        try:
            refresh = self.cipher.decrypt(account.encrypted_refresh_token)
        except ValueError:
            refresh = ""
        if refresh:
            await self.oauth.revoke(refresh)
        view = self._view(account)
        await self.accounts.delete(account.id)
        await self._audit(
            AuditEventType.EMAIL_ACCOUNT_DISCONNECTED,
            actor=actor,
            entity_id=str(account_id),
            payload={
                "provider": EmailProvider.ZOHO_MAIL.value,
                "email_address": view.email_address,
                "region_domain": view.region_domain,
            },
        )
        return view


def email_messages_for_tender(
    session: AsyncSession,
    *,
    tender_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> Any:
    """Small helper kept here so route modules stay thin."""

    return EmailMessageRepository(session).list_messages(
        tender_id=tender_id,
        limit=limit,
        offset=offset,
    )
