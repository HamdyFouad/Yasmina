"""Connected mailbox orchestration: OAuth connect, sync, send and linking."""

from __future__ import annotations

import html
import logging
import mimetypes
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID, uuid4

from bs4 import BeautifulSoup
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from src.config import Settings
from src.integrations.clamav_client import ClamAVError, ClamAVScanner
from src.models.email_quotes import ExtractedSupplierQuote
from src.models.enums import (
    AuditEventType,
    DocumentExtractionStatus,
    EmailAccountStatus,
    EmailDirection,
    EmailProvider,
    EmailQuoteParseStatus,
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
    ZohoAttachment,
    ZohoMailClient,
    ZohoMailError,
    ZohoMessageContent,
    ZohoMessageSummary,
    ZohoOAuthClient,
    ZohoOAuthError,
    is_expiring,
)
from src.services.email_quote_drafts import upsert_supplier_quote_from_email
from src.services.email_quote_parser import (
    EmailQuoteParser,
    ParsedEmailQuote,
    QuoteAttachmentText,
)
from src.services.pdf_text import ocr_available
from src.services.tender_documents import extract_document_text

__all__ = [
    "EmailAccountService",
    "EmailAccountServiceError",
    "EmailAttachmentBlocked",
    "EmailAttachmentData",
    "EmailAttachmentUnavailable",
    "EmailLinkError",
    "EmailNotFoundError",
    "EmailReauthRequired",
    "EmailReparseError",
    "EmailReparseOutcome",
    "EmailSyncResult",
    "EmailLinker",
]

logger = logging.getLogger("yasmina.email_accounts")

T = TypeVar("T")


class EmailAccountServiceError(RuntimeError):
    """Base error for mailbox operations."""


class EmailNotFoundError(EmailAccountServiceError):
    """Raised when an account/message does not exist."""


class EmailReauthRequired(EmailAccountServiceError):
    """Raised when Zoho rejects a refresh token."""


class EmailAttachmentUnavailable(EmailAccountServiceError):
    """Raised when an attachment cannot be served safely right now."""


class EmailAttachmentBlocked(EmailAccountServiceError):
    """Raised when an attachment fails the malware scan."""


class EmailLinkError(EmailAccountServiceError):
    """Raised when an email message cannot be linked to a tender."""


class EmailReparseError(EmailAccountServiceError):
    """Raised when an email message cannot be re-parsed safely."""


class EmailReparseOutcome:
    """Result of a manual re-parse that unpacks as ``(view, created, extracted)``."""

    __slots__ = ("view", "created", "extracted", "updated", "skipped_reason", "warning")

    def __init__(
        self,
        view: EmailMessageView,
        created: bool,
        extracted: bool,
        *,
        updated: bool = True,
        skipped_reason: str | None = None,
        warning: str | None = None,
    ) -> None:
        self.view = view
        self.created = created
        self.extracted = extracted
        self.updated = updated
        self.skipped_reason = skipped_reason
        self.warning = warning

    def __iter__(self) -> Any:
        yield self.view
        yield self.created
        yield self.extracted

    def __len__(self) -> int:
        return 3

    def __getitem__(self, index: int) -> Any:
        return (self.view, self.created, self.extracted)[index]


@dataclass(frozen=True, slots=True)
class OutboundAttachment:
    """One attachment uploaded and sent through Zoho Mail."""

    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class EmailSyncResult:
    account_id: UUID
    fetched: int
    stored: int
    supplier_linked: int
    tender_linked: int
    last_received_at: datetime | None
    attachments_scanned: int = 0
    quotes_extracted: int = 0
    draft_offers_created: int = 0
    supplier_quotes_created: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "account_id": str(self.account_id),
            "fetched": self.fetched,
            "stored": self.stored,
            "supplier_linked": self.supplier_linked,
            "tender_linked": self.tender_linked,
            "last_received_at": (self.last_received_at.isoformat() if self.last_received_at else None),
            "attachments_scanned": self.attachments_scanned,
            "quotes_extracted": self.quotes_extracted,
            "draft_offers_created": self.draft_offers_created,
            "supplier_quotes_created": self.supplier_quotes_created,
        }


@dataclass(frozen=True, slots=True)
class EmailAttachmentData:
    """Scanned attachment bytes ready to be streamed to an authenticated user."""

    data: bytes
    filename: str
    content_type: str


def strip_html(value: str | None) -> str:
    if not value:
        return ""
    soup = BeautifulSoup(value, "html.parser")
    for node in soup(["script", "style", "noscript"]):
        node.decompose()
    for table in reversed(soup.find_all("table")):
        rows: list[str] = []
        for row in table.find_all("tr"):
            cells = [" ".join(cell.get_text(" ", strip=True).split()) for cell in row.find_all(["th", "td"])]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            table.replace_with("\n" + "\n".join(rows) + "\n")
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
        scanner: ClamAVScanner | None = None,
        quote_parser: EmailQuoteParser | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.oauth = oauth
        self.mail = mail
        self.cipher = cipher or EmailTokenCipher.from_settings(settings)
        self.audit = audit or AuditService(session)
        self.scanner = scanner
        self.quote_parser = quote_parser or EmailQuoteParser(settings)
        self.accounts = EmailAccountRepository(session)
        self.messages = EmailMessageRepository(session)

    @property
    def configured(self) -> bool:
        return self.settings.zoho_oauth_configured

    async def has_active_account(self) -> bool:
        return await self.accounts.get_default_active() is not None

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
        entity_type: str = "connected_email_account",
    ) -> None:
        try:
            await self.audit.append(
                event_type=event,
                actor=actor,
                entity_type=entity_type,
                entity_id=entity_id,
                payload=payload,
            )
        except AuditServiceError:
            await self.session.rollback()
            logger.warning("email account audit append failed", exc_info=True)

    async def access_token(
        self,
        account: ConnectedEmailAccount,
        *,
        actor: str,
        force: bool = False,
    ) -> str:
        encrypted = account.encrypted_access_token
        try:
            access = self.cipher.decrypt(encrypted)
        except ValueError as exc:
            await self.accounts.mark_reauth_required(account.id, "stored access token is invalid")
            raise EmailReauthRequired("stored access token is invalid") from exc
        if not force and not is_expiring(account.token_expires_at):
            return access
        return await self._refresh_access_token(account, actor=actor)

    async def _refresh_access_token(
        self,
        account: ConnectedEmailAccount,
        *,
        actor: str,
    ) -> str:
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

    async def _with_fresh_token(
        self,
        account: ConnectedEmailAccount,
        actor: str,
        call: Callable[[str], Awaitable[T]],
    ) -> T:
        token = await self.access_token(account, actor=actor)
        try:
            return await call(token)
        except ZohoMailError as exc:
            if exc.status_code != 401:
                raise
            fresh = await self.access_token(account, actor=actor, force=True)
            return await call(fresh)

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
        cursor = self._cursor(account.sync_cursor)
        try:
            return await self._sync_account(account, actor=actor, cursor=cursor)
        except (EmailReauthRequired, EmailNotFoundError):
            raise
        except Exception as exc:
            message = f"Mailbox sync failed: {exc}"
            await self.session.rollback()
            logger.exception("mailbox sync failed account=%s", account_id)
            try:
                await self.accounts.mark_error(account_id, message)
            except Exception:
                logger.exception("could not persist mailbox sync error account=%s", account_id)
            raise EmailAccountServiceError(message) from exc

    async def _sync_account(
        self,
        account: ConnectedEmailAccount,
        *,
        actor: str,
        cursor: datetime | None,
    ) -> EmailSyncResult:
        linker = EmailLinker(self.session)
        account_id = account.id
        account_email = account.email_address
        summaries = await self._fetch_summaries(account, actor=actor)
        fetched = 0
        stored = 0
        supplier_links = 0
        tender_links = 0
        attachments_scanned = 0
        quotes_extracted = 0
        draft_offers_created = 0
        supplier_quotes_created = 0
        last_received = cursor
        seen: set[str] = set()
        # Oldest first: a later reply in the same thread can then supersede the
        # draft created from the earlier message during the same sync pass.
        for summary in sorted(summaries, key=lambda item: item.received_at):
            try:
                if summary.message_id in seen:
                    continue
                seen.add(summary.message_id)
                if cursor is not None and summary.received_at <= cursor:
                    continue
                fetched += 1
                direction = (
                    EmailDirection.OUTBOUND
                    if summary.from_email.strip().casefold() == account_email.strip().casefold()
                    else EmailDirection.INBOUND
                )
                content = await self._content(account, actor, summary)
                body = content.text or strip_html(content.html) or summary.summary
                subject = summary.subject or content.subject or "(no subject)"
                folder_id = summary.folder_id or content.folder_id
                attachment_metadata: tuple[dict[str, Any], ...] = ()
                attachment_texts: tuple[QuoteAttachmentText, ...] = ()
                looks_attached = "attach" in body.casefold() or "anhang" in body.casefold()
                wants_attachments = (
                    summary.has_attachments
                    or bool(content.attachments)
                    or (looks_attached and bool(folder_id))
                )
                if direction is EmailDirection.INBOUND and folder_id and wants_attachments:
                    attachment_metadata, attachment_texts, scanned = await self._attachment_details(
                        account,
                        actor=actor,
                        summary=summary,
                        folder_id=folder_id,
                        content=content,
                    )
                    attachments_scanned += scanned
                attachment_body = "\n".join(item.text for item in attachment_texts)
                link_body = f"{body}\n{attachment_body}".strip()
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
                    body=link_body,
                    thread_id=summary.thread_id,
                    account_id=account_id,
                )
                if supplier_id is not None:
                    supplier_links += 1
                if tender_id is not None:
                    tender_links += 1
                row = await self.messages.upsert_message(
                    account_id=account_id,
                    provider_message_id=summary.message_id,
                    provider_thread_id=summary.thread_id,
                    folder_id=folder_id,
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
                    has_attachments=summary.has_attachments or bool(attachment_metadata),
                    matched_supplier_id=supplier_id,
                    matched_tender_id=tender_id,
                    attachments=attachment_metadata,
                )
                stored += 1
                if last_received is None or summary.received_at > last_received:
                    last_received = summary.received_at
                if direction is EmailDirection.INBOUND and tender_id is not None:
                    parsed, created = await self._parse_and_upsert_supplier_quote(
                        account,
                        row=row,
                        actor=actor,
                        subject=subject,
                        body_text=body,
                        body_html=content.html,
                        attachments=attachment_texts,
                    )
                    if parsed.status is EmailQuoteParseStatus.EXTRACTED:
                        quotes_extracted += 1
                    if created:
                        supplier_quotes_created += 1
            except (EmailReauthRequired, EmailNotFoundError):
                raise
            except Exception:
                await self.session.rollback()
                logger.exception(
                    "mailbox message sync failed account=%s message=%s",
                    account_id,
                    summary.message_id,
                )
                # Rollback expires every ORM instance; reload the account before
                # the next message so later iterations never touch expired state
                # outside the async greenlet (which would mask the real error).
                try:
                    refreshed = await self.accounts.get(account_id)
                except Exception:
                    refreshed = None
                if refreshed is not None:
                    account = refreshed
                continue
        synced_at = datetime.now(UTC)
        await self.accounts.mark_synced(
            account_id,
            synced_at=synced_at,
            cursor=last_received.isoformat() if last_received else None,
        )
        await self._audit(
            AuditEventType.EMAIL_SYNCED,
            actor=actor,
            entity_id=str(account_id),
            payload={
                "email_address": account_email,
                "fetched": fetched,
                "stored": stored,
                "supplier_linked": supplier_links,
                "tender_linked": tender_links,
                "attachments_scanned": attachments_scanned,
                "quotes_extracted": quotes_extracted,
                "draft_offers_created": draft_offers_created,
                "supplier_quotes_created": supplier_quotes_created,
                "last_received_at": last_received.isoformat() if last_received else None,
            },
        )
        return EmailSyncResult(
            account_id=account_id,
            fetched=fetched,
            stored=stored,
            supplier_linked=supplier_links,
            tender_linked=tender_links,
            last_received_at=last_received,
            attachments_scanned=attachments_scanned,
            quotes_extracted=quotes_extracted,
            draft_offers_created=draft_offers_created,
            supplier_quotes_created=supplier_quotes_created,
        )

    async def _fetch_summaries(
        self,
        account: ConnectedEmailAccount,
        *,
        actor: str,
    ) -> list[ZohoMessageSummary]:
        account_id = account.provider_account_id or ""
        max_messages = self.settings.email_sync_max_messages
        page_size = self.settings.email_sync_page_size
        summaries: list[ZohoMessageSummary] = []
        start = 1
        while len(summaries) < max_messages:
            page_start = start
            page_limit = min(page_size, max_messages - len(summaries))

            async def fetch_page(
                token: str,
                *,
                start: int = page_start,
                limit: int = page_limit,
            ) -> list[ZohoMessageSummary]:
                return await self.mail.messages(
                    token,
                    account_id,
                    include_sent=True,
                    include_to=True,
                    limit=limit,
                    start=start,
                )

            batch = await self._with_fresh_token(account, actor, fetch_page)
            if not batch:
                break
            summaries.extend(batch)
            if len(batch) < page_size:
                break
            start += len(batch)
        return summaries[:max_messages]

    async def _attachment_details(
        self,
        account: ConnectedEmailAccount,
        *,
        actor: str,
        summary: ZohoMessageSummary,
        folder_id: str | None,
        content: ZohoMessageContent | None = None,
    ) -> tuple[tuple[dict[str, Any], ...], tuple[QuoteAttachmentText, ...], int]:
        """Download, scan and text-extract one message's attachments.

        Metadata is always returned (even for skipped/unsupported files) so the
        dashboard can list attachments and explain why no quote was parsed.
        """

        if not folder_id:
            return (), (), 0
        account_id = account.provider_account_id or ""
        attachments: list[ZohoAttachment] = []
        try:
            attachments = list(
                await self._with_fresh_token(
                    account,
                    actor,
                    lambda token: self.mail.attachment_info(
                        token,
                        account_id,
                        folder_id,
                        summary.message_id,
                    ),
                )
            )
        except ZohoMailError as exc:
            logger.warning("attachment info failed message=%s: %s", summary.message_id, exc)
        if not attachments and content is not None:
            attachments = list(content.attachments)

        supported = {".pdf", ".xlsx", ".xls", ".csv", ".docx"}
        max_bytes = self.settings.email_sync_attachment_max_bytes
        metadata: list[dict[str, Any]] = []
        texts: list[QuoteAttachmentText] = []
        scanned = 0
        for attachment in attachments:
            filename = Path(attachment.name).name or "attachment"
            suffix = Path(filename).suffix.casefold()
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            entry: dict[str, Any] = {
                "attachment_id": attachment.attachment_id,
                "filename": filename,
                "content_type": content_type,
                "size": attachment.size,
                "inline": attachment.inline,
                "supported": suffix in supported,
                "scan_status": "skipped",
                "text_status": "not_attempted",
                "text_chars": 0,
                "text_preview": None,
                "page_count": None,
                "table_count": None,
                "ocr_pages": None,
                "error": None,
            }
            if attachment.size is not None and attachment.size > max_bytes:
                entry["text_status"] = "too_large"
                entry["error"] = f"attachment exceeds {max_bytes} bytes"
                metadata.append(entry)
                continue

            attachment_id = attachment.attachment_id

            async def download(token: str, attachment_id: str = attachment_id) -> bytes:
                return await self.mail.download_attachment(
                    token,
                    account_id,
                    folder_id or "",
                    summary.message_id,
                    attachment_id,
                )

            try:
                data = await self._with_fresh_token(account, actor, download)
            except (ZohoMailError, EmailAccountServiceError) as exc:
                entry["text_status"] = "download_failed"
                entry["error"] = str(exc)[:500]
                metadata.append(entry)
                continue
            if len(data) > max_bytes:
                entry["text_status"] = "too_large"
                entry["error"] = f"attachment exceeds {max_bytes} bytes"
                metadata.append(entry)
                continue
            scanned += 1

            if self.scanner is not None:
                try:
                    verdict = await self.scanner.scan_bytes(data)
                except ClamAVError as exc:
                    # Text extraction works on bytes in memory and never serves
                    # them, so an unavailable scanner must not hide quotes. The
                    # viewer endpoint still fails closed for such attachments.
                    entry["scan_status"] = "unavailable"
                    entry["error"] = f"malware scan unavailable: {exc}"[:500]
                    logger.warning(
                        "attachment scan unavailable message=%s name=%s: %s",
                        summary.message_id,
                        filename,
                        exc,
                    )
                else:
                    entry["scan_status"] = "clean" if verdict.clean else "infected"
                    if not verdict.clean:
                        entry["text_status"] = "quarantined"
                        entry["error"] = f"malware signature {verdict.signature or 'detected'}"
                        metadata.append(entry)
                        continue

            if suffix not in supported:
                entry["text_status"] = "unsupported"
                metadata.append(entry)
                continue
            try:
                result = await run_in_threadpool(
                    extract_document_text,
                    filename,
                    data,
                    text_limit=self.settings.email_sync_attachment_text_limit,
                )
            except Exception as exc:  # extraction must never break the sync
                entry["text_status"] = "failed"
                entry["error"] = str(exc)[:500]
                metadata.append(entry)
                continue

            extra = result.metadata or {}
            entry["page_count"] = extra.get("page_count")
            entry["table_count"] = extra.get("table_count")
            entry["ocr_pages"] = extra.get("ocr_pages")
            if result.text:
                entry["text_status"] = "extracted"
                entry["text_chars"] = len(result.text)
                entry["text_preview"] = " ".join(result.text.split())[:300]
                texts.append(QuoteAttachmentText(filename=filename, text=result.text))
            elif result.status is DocumentExtractionStatus.FAILED:
                entry["text_status"] = "failed"
                entry["error"] = (result.error or "text extraction failed")[:500]
            else:
                entry["text_status"] = "no_text"
                if suffix == ".pdf":
                    entry["error"] = (
                        "PDF has no text layer (scanned image); OCR is unavailable on this host"
                        if not ocr_available()
                        else "PDF text layer and OCR produced no text"
                    )
                else:
                    entry["error"] = (result.error or "no readable text")[:500]
            metadata.append(entry)
        return tuple(metadata), tuple(texts), scanned

    async def _parse_and_upsert_supplier_quote(
        self,
        account: ConnectedEmailAccount,
        *,
        row: Any,
        actor: str,
        subject: str,
        body_text: str,
        body_html: str | None,
        attachments: tuple[QuoteAttachmentText, ...],
    ) -> tuple[ParsedEmailQuote, bool]:
        if (
            row.quote_parse_status == EmailQuoteParseStatus.EXTRACTED.value
            and row.supplier_quote_id is not None
        ):
            parsed = ParsedEmailQuote(
                status=EmailQuoteParseStatus.EXTRACTED,
                quote=ExtractedSupplierQuote.model_validate(row.parsed_quote_json or {}),
            )
            return parsed, False
        context = (
            f"Supplier mailbox: {account.email_address}\n"
            f"From: {row.from_name or ''} <{row.from_email}>\n"
            f"Subject: {subject}"
        )
        parsed = await self.quote_parser.parse(
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            attachments=attachments,
            context=context,
        )
        await self.messages.update_quote_parse(
            row.id,
            parsed_quote_json=parsed.as_json(),
            quote_parse_status=parsed.status.value,
            supplier_quote_id=row.supplier_quote_id,
        )
        supplier_quote_id = row.supplier_quote_id
        created = False
        if parsed.status is EmailQuoteParseStatus.EXTRACTED:
            supplier_quote_id, created = await upsert_supplier_quote_from_email(
                self.session,
                message=row,
                quote=parsed.quote,
                settings=self.settings,
                actor=actor,
                audit=self.audit,
            )
            if supplier_quote_id is not None and supplier_quote_id != row.supplier_quote_id:
                await self.messages.update_quote_parse(
                    row.id,
                    parsed_quote_json=parsed.as_json(),
                    quote_parse_status=parsed.status.value,
                    supplier_quote_id=supplier_quote_id,
                )
        return parsed, created

    async def reparse_message(
        self,
        message_id: UUID,
        *,
        actor: str,
    ) -> EmailReparseOutcome:
        row = await self.messages.get(message_id)
        if row is None:
            raise EmailNotFoundError("email message not found")
        if row.direction is not EmailDirection.INBOUND:
            raise EmailReparseError("only inbound supplier messages can be reparsed")
        if row.account_id is None:
            raise EmailNotFoundError("email message is not linked to a connected account")
        account = await self.accounts.get(row.account_id)
        if account is None:
            raise EmailNotFoundError("connected email account not found")

        stored_attachments = tuple(row.attachments_json or ())
        has_stored_attachments = bool(stored_attachments)
        existing_extracted = row.quote_parse_status == EmailQuoteParseStatus.EXTRACTED.value and bool(
            row.parsed_quote_json
        )
        refresh_failed = False
        warning: str | None = None
        attachments: tuple[QuoteAttachmentText, ...] = ()
        body_html: str | None = None
        if account.provider_account_id and account.status is EmailAccountStatus.ACTIVE:
            try:
                summary = ZohoMessageSummary(
                    message_id=row.provider_message_id,
                    thread_id=row.provider_thread_id,
                    folder_id=row.folder_id,
                    from_email=row.from_email,
                    from_name=row.from_name,
                    to_emails=tuple(row.to_emails or ()),
                    cc_emails=tuple(row.cc_emails or ()),
                    subject=row.subject,
                    summary=row.snippet,
                    received_at=row.received_at,
                    is_unread=row.is_unread,
                    has_attachments=row.has_attachments,
                )
                content = await self._content(account, actor, summary)
                body_html = content.html
                folder_id = row.folder_id or content.folder_id
                if folder_id and (
                    row.has_attachments or bool(content.attachments) or summary.has_attachments
                ):
                    try:
                        metadata, attachments, _ = await self._attachment_details(
                            account,
                            actor=actor,
                            summary=summary,
                            folder_id=folder_id,
                            content=content,
                        )
                    except EmailReauthRequired:
                        raise
                    except (ZohoMailError, EmailAccountServiceError) as exc:
                        refresh_failed = has_stored_attachments
                        warning = (
                            "Could not refresh attachments from Zoho Mail; kept the previously "
                            f"extracted quote ({exc})."
                        )
                        logger.warning(
                            "reparse attachment refresh failed message=%s: %s",
                            message_id,
                            exc,
                        )
                    else:
                        new_extracted = any(entry.get("text_status") == "extracted" for entry in metadata)
                        failed_download = any(
                            entry.get("text_status") in {"download_failed", "failed"} for entry in metadata
                        )
                        if has_stored_attachments and not new_extracted and (failed_download or not metadata):
                            refresh_failed = True
                            warning = (
                                "Could not refresh the previously extracted attachment; kept the "
                                "previous quote."
                            )
                            logger.warning(
                                "reparse attachment download failed message=%s; keeping previous quote",
                                message_id,
                            )
                        else:
                            await self.messages.update_attachments(row.id, metadata)
                if content.text and len(content.text) > len(row.body_text or ""):
                    await self.messages.update_body(row.id, content.text)
                    row.body_text = content.text
            except (EmailReauthRequired, ZohoMailError, EmailAccountServiceError) as exc:
                if has_stored_attachments:
                    refresh_failed = True
                    warning = (
                        "Could not refresh the message from Zoho Mail; kept the previously extracted "
                        f"quote ({exc})."
                    )
                logger.warning("reparse refresh failed message=%s: %s", message_id, exc)

        if (
            has_stored_attachments
            and existing_extracted
            and (account.status is not EmailAccountStatus.ACTIVE or not account.provider_account_id)
        ):
            refresh_failed = True
            warning = warning or ("Mailbox account is not active; kept the previously extracted quote.")

        if refresh_failed and existing_extracted and has_stored_attachments:
            parsed = ParsedEmailQuote(
                status=EmailQuoteParseStatus.EXTRACTED,
                quote=ExtractedSupplierQuote.model_validate(row.parsed_quote_json or {}),
            )
            supplier_quote_id = row.supplier_quote_id
            created = False
            updated = False
            skipped_reason = "attachment_refresh_failed"
        else:
            context = (
                f"Supplier mailbox: {account.email_address}\n"
                f"From: {row.from_name or ''} <{row.from_email}>\n"
                f"Subject: {row.subject}"
            )
            parsed = await self.quote_parser.parse(
                subject=row.subject,
                body_text=row.body_text or "",
                body_html=body_html,
                attachments=attachments,
                context=context,
            )
            await self.messages.update_quote_parse(
                row.id,
                parsed_quote_json=parsed.as_json(),
                quote_parse_status=parsed.status.value,
                supplier_quote_id=row.supplier_quote_id,
            )
            supplier_quote_id = row.supplier_quote_id
            created = False
            updated = parsed.status is EmailQuoteParseStatus.EXTRACTED
            skipped_reason = None
            if parsed.status is EmailQuoteParseStatus.EXTRACTED:
                upsert = await upsert_supplier_quote_from_email(
                    self.session,
                    message=row,
                    quote=parsed.quote,
                    settings=self.settings,
                    actor=actor,
                    audit=self.audit,
                )
                supplier_quote_id = upsert.quote_id
                created = upsert.created
                updated = upsert.updated
                skipped_reason = upsert.skipped_reason
                if supplier_quote_id is not None and supplier_quote_id != row.supplier_quote_id:
                    await self.messages.update_quote_parse(
                        row.id,
                        parsed_quote_json=parsed.as_json(),
                        quote_parse_status=parsed.status.value,
                        supplier_quote_id=supplier_quote_id,
                    )
        await self.audit.append(
            event_type=AuditEventType.EMAIL_SYNCED,
            actor=actor,
            entity_type="email_message",
            entity_id=str(row.id),
            payload={
                "action": "reparse",
                "quote_parse_status": parsed.status.value,
                "supplier_quote_id": str(supplier_quote_id) if supplier_quote_id else None,
                "supplier_quote_updated": updated,
                "skipped_reason": skipped_reason,
                "warning": warning,
            },
        )
        views = await self.messages.list_messages(message_id=row.id, limit=1)
        view = views[0] if views else self._fallback_view(row)
        return EmailReparseOutcome(
            view,
            created,
            parsed.status is EmailQuoteParseStatus.EXTRACTED,
            updated=updated,
            skipped_reason=skipped_reason,
            warning=warning,
        )

    async def link_message_to_tender(
        self,
        message_id: UUID,
        *,
        tender_id: UUID,
        actor: str,
    ) -> EmailReparseOutcome:
        """Attach an inbound supplier e-mail to a tender and parse its quote."""

        row = await self.messages.get(message_id)
        if row is None:
            raise EmailNotFoundError("email message not found")
        if row.direction is not EmailDirection.INBOUND:
            raise EmailLinkError("only inbound supplier messages can be linked to a tender")
        tender = await self.session.get(Tender, tender_id)
        if tender is None:
            raise EmailNotFoundError("tender not found")
        supplier_id = await EmailLinker(self.session).supplier_for((row.from_email,))
        linked = await self.messages.link_message(
            message_id,
            tender_id=tender_id,
            supplier_id=supplier_id,
        )
        if linked is None:
            raise EmailNotFoundError("email message not found")
        await self.audit.append(
            event_type=AuditEventType.EMAIL_LINKED_TO_TENDER,
            actor=actor,
            entity_type="email_message",
            entity_id=str(row.id),
            payload={
                "tender_id": str(tender_id),
                "supplier_id": str(supplier_id) if supplier_id else None,
            },
        )
        return await self.reparse_message(message_id, actor=actor)

    async def record_outbound_message(
        self,
        *,
        from_email: str,
        from_name: str | None,
        to_emails: tuple[str, ...],
        subject: str,
        body_text: str,
        tender_id: UUID | None = None,
        private_purchase_id: UUID | None = None,
        actor: str,
        channel: str,
    ) -> EmailMessageView:
        """Persist an outbound message copy (for example an SMTP RFQ) to the tender thread."""

        supplier_id = await EmailLinker(self.session).supplier_for(to_emails)
        row = await self.messages.create_outbound_message(
            provider_message_id=f"{channel}-{uuid4()}",
            provider_thread_id=None,
            folder_id=channel,
            from_email=from_email,
            from_name=from_name,
            to_emails=to_emails,
            subject=subject,
            body_text=body_text,
            matched_supplier_id=supplier_id,
            matched_tender_id=tender_id,
        )
        if private_purchase_id is not None:
            audit_entity_type = "private_opportunity"
            audit_entity_id = str(private_purchase_id)
        elif tender_id is not None:
            audit_entity_type = "tender"
            audit_entity_id = str(tender_id)
        else:
            audit_entity_type = "email_message"
            audit_entity_id = str(row.id)
        await self._audit(
            AuditEventType.EMAIL_SENT,
            actor=actor,
            entity_id=audit_entity_id,
            entity_type=audit_entity_type,
            payload={
                "channel": channel,
                "from": from_email,
                "to": list(to_emails),
                "subject": subject[:500],
                "tender_id": str(tender_id) if tender_id is not None else None,
                "private_purchase_id": (
                    str(private_purchase_id) if private_purchase_id is not None else None
                ),
                "message_id": row.provider_message_id,
            },
        )
        views = await self.messages.list_messages(message_id=row.id, limit=1)
        return views[0] if views else self._fallback_view(row)

    @staticmethod
    def _cursor(raw: str | None) -> datetime | None:
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return value.astimezone(UTC)
        except ValueError:
            return None

    async def _content(
        self,
        account: ConnectedEmailAccount,
        actor: str,
        summary: ZohoMessageSummary,
    ) -> ZohoMessageContent:
        try:
            return await self._with_fresh_token(
                account,
                actor,
                lambda token: self.mail.message_content(
                    token,
                    account.provider_account_id or "",
                    summary.message_id,
                    folder_id=summary.folder_id,
                ),
            )
        except ZohoMailError:
            return ZohoMessageContent(
                message_id=summary.message_id,
                html=None,
                text=summary.summary or None,
                subject=summary.subject or None,
            )

    async def attachment_bytes(
        self,
        message_id: UUID,
        attachment_id: str,
        *,
        actor: str,
        download: bool = False,
    ) -> EmailAttachmentData:
        """Fetch one stored attachment for viewing/download after a clean scan."""

        row = await self.messages.get(message_id)
        if row is None:
            raise EmailNotFoundError("email message not found")
        if row.account_id is None:
            raise EmailNotFoundError("email message is not linked to a connected account")
        account = await self.accounts.get(row.account_id)
        if account is None:
            raise EmailNotFoundError("connected email account not found")
        metadata = next(
            (
                item
                for item in (row.attachments_json or ())
                if str(item.get("attachment_id")) == str(attachment_id)
            ),
            None,
        )
        if metadata is None:
            raise EmailNotFoundError("attachment not found")
        filename = str(metadata.get("filename") or "attachment")
        content_type = str(metadata.get("content_type") or "application/octet-stream")
        if not account.provider_account_id or not row.folder_id:
            raise EmailAccountServiceError("attachment is not available from the mailbox")

        async def fetch(token: str) -> bytes:
            return await self.mail.download_attachment(
                token,
                account.provider_account_id or "",
                row.folder_id or "",
                row.provider_message_id,
                str(attachment_id),
            )

        try:
            data = await self._with_fresh_token(account, actor, fetch)
        except ZohoMailError as exc:
            raise EmailAccountServiceError(f"attachment download failed: {exc}") from exc
        if self.scanner is not None:
            try:
                verdict = await self.scanner.scan_bytes(data)
            except ClamAVError as exc:
                raise EmailAttachmentUnavailable(
                    "attachment malware scan is currently unavailable; refusing to open it"
                ) from exc
            if not verdict.clean:
                raise EmailAttachmentBlocked(
                    f"attachment failed the malware scan ({verdict.signature or 'infected'})"
                )
        try:
            await self.audit.append(
                event_type=AuditEventType.EMAIL_ATTACHMENT_VIEWED,
                actor=actor,
                entity_type="email_message",
                entity_id=str(row.id),
                payload={
                    "attachment": filename,
                    "action": "download" if download else "view",
                },
            )
        except AuditServiceError:
            logger.warning("attachment audit append failed", exc_info=True)
        return EmailAttachmentData(data=data, filename=filename, content_type=content_type)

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
        attachments: tuple[OutboundAttachment, ...] = (),
    ) -> EmailMessageView:
        account = await self.accounts.get(account_id)
        if account is None:
            raise EmailNotFoundError("connected email account not found")
        if not account.provider_account_id:
            raise EmailAccountServiceError("connected account is missing the Zoho accountId")
        token = await self.access_token(account, actor=actor)
        reply_target = None
        reply_via_provider = False
        if reply_to_message_id is not None:
            reply_target = await self.messages.get(reply_to_message_id)
            if reply_target is None:
                raise EmailNotFoundError("reply target message not found")
            if reply_target.account_id is not None and reply_target.account_id != account.id:
                raise EmailNotFoundError("reply target message not found")
            reply_via_provider = reply_target.account_id == account.id
        clean_subject = subject.strip() or "(no subject)"
        content_html = "<p>" + html.escape(body_text).replace("\n", "<br>") + "</p>"
        target_tender = tender_id or (reply_target.matched_tender_id if reply_target else None)
        uploaded: tuple[Any, ...] = ()
        try:
            if attachments:
                uploaded = tuple(
                    [
                        await self.mail.upload_attachment(
                            token,
                            account.provider_account_id,
                            filename=item.filename,
                            data=item.data,
                        )
                        for item in attachments
                    ]
                )
            send_kwargs: dict[str, Any] = {}
            if uploaded:
                send_kwargs["attachments"] = uploaded
            if reply_via_provider and reply_target is not None:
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
                    **send_kwargs,
                )
        except ZohoMailError as exc:
            await self.accounts.mark_error(account.id, str(exc))
            raise EmailAccountServiceError(f"Zoho Mail send failed: {exc}") from exc
        provider_message_id = str(
            sent.get("messageId") or sent.get("message_id") or sent.get("id") or f"local:{uuid4()}"
        )
        thread_source = sent.get("threadId") or sent.get("thread_id")
        if thread_source:
            thread_id: str | None = str(thread_source)
        elif reply_target is not None:
            thread_id = reply_target.provider_thread_id if reply_via_provider else None
        else:
            thread_id = None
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
            folder_id=reply_target.folder_id if reply_via_provider and reply_target else "sent",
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
            has_attachments=bool(attachments),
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
                "reply_via_provider": reply_via_provider,
            },
        )
        messages = await self.messages.list_messages(message_id=row.id, limit=1)
        return messages[0] if messages else self._fallback_view(row)

    async def save_draft_to_zoho(
        self,
        *,
        to_emails: tuple[str, ...],
        subject: str,
        body_text: str,
        actor: str,
    ) -> dict[str, Any]:
        """Save a message as a Zoho draft without sending it."""

        account = await self.accounts.get_default_active()
        if account is None:
            raise EmailAccountServiceError("No active Zoho Mail account is connected")
        clean_subject = subject.strip()[:500] or "(no subject)"
        content = "<p>" + html.escape(body_text).replace("\n", "<br>") + "</p>"
        account_id = account.provider_account_id or ""

        async def save(token: str) -> dict[str, Any]:
            return await self.mail.save_draft(
                token,
                account_id,
                from_address=account.email_address,
                to_address=",".join(to_emails),
                subject=clean_subject,
                content=content,
            )

        try:
            result = await self._with_fresh_token(account, actor, save)
        except ZohoMailError as exc:
            raise EmailAccountServiceError(f"Zoho draft save failed: {exc}") from exc
        return {
            "account_id": str(account.id),
            "email_address": account.email_address,
            "message": result,
        }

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
            attachments=tuple(row.attachments_json or ()),
            parsed_quote_json=row.parsed_quote_json,
            quote_parse_status=row.quote_parse_status,
            draft_offer_id=row.draft_offer_id,
            draft_offer_number=None,
            draft_offer_status=None,
            matched_supplier_id=row.matched_supplier_id,
            matched_supplier_name=None,
            matched_tender_id=row.matched_tender_id,
            matched_tender_number=None,
            created_at=row.created_at,
            supplier_quote_id=row.supplier_quote_id,
            supplier_quote_reference=None,
            supplier_quote_status=None,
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
