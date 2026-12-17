"""Persistence for connected mailboxes and synced email messages."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.enums import EmailAccountStatus, EmailDirection, EmailProvider
from src.models.orm import ConnectedEmailAccount, EmailMessage, Supplier, Tender
from src.models.orm import CustomerOffer as CustomerOfferORM
from src.models.orm import SupplierQuote as SupplierQuoteORM

__all__ = [
    "ConnectedEmailAccountView",
    "EmailAccountRepository",
    "EmailAccountRepositoryError",
    "EmailMessageRepository",
    "EmailMessageView",
]


class EmailAccountRepositoryError(RuntimeError):
    """Raised when an email-account operation cannot be persisted."""


@dataclass(frozen=True, slots=True)
class ConnectedEmailAccountView:
    id: UUID
    provider: str
    region_domain: str
    email_address: str
    display_name: str | None
    provider_account_id: str | None
    scopes: tuple[str, ...]
    token_expires_at: datetime
    sync_cursor: str | None
    status: str
    last_error: str | None
    last_synced_at: datetime | None
    is_default_sender: bool
    connected_by: str
    created_at: datetime
    updated_at: datetime

    def as_dict(self, *, message_count: int = 0) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "provider": self.provider,
            "region_domain": self.region_domain,
            "email_address": self.email_address,
            "display_name": self.display_name,
            "provider_account_id": self.provider_account_id,
            "scopes": list(self.scopes),
            "token_expires_at": self.token_expires_at.isoformat(),
            "sync_cursor": self.sync_cursor,
            "status": self.status,
            "last_error": self.last_error,
            "last_synced_at": (self.last_synced_at.isoformat() if self.last_synced_at is not None else None),
            "is_default_sender": self.is_default_sender,
            "connected_by": self.connected_by,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "message_count": message_count,
        }


def _account_view(row: ConnectedEmailAccount) -> ConnectedEmailAccountView:
    return ConnectedEmailAccountView(
        id=row.id,
        provider=row.provider.value if hasattr(row.provider, "value") else str(row.provider),
        region_domain=row.region_domain,
        email_address=row.email_address,
        display_name=row.display_name,
        provider_account_id=row.provider_account_id,
        scopes=tuple(row.scopes or ()),
        token_expires_at=row.token_expires_at,
        sync_cursor=row.sync_cursor,
        status=row.status.value if hasattr(row.status, "value") else str(row.status),
        last_error=row.last_error,
        last_synced_at=row.last_synced_at,
        is_default_sender=row.is_default_sender,
        connected_by=row.connected_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class EmailAccountRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_accounts(self) -> list[ConnectedEmailAccountView]:
        rows = (
            (
                await self.session.execute(
                    select(ConnectedEmailAccount).order_by(
                        ConnectedEmailAccount.is_default_sender.desc(),
                        ConnectedEmailAccount.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        return [_account_view(row) for row in rows]

    async def list_rows(self) -> list[ConnectedEmailAccount]:
        return list(
            (
                await self.session.execute(
                    select(ConnectedEmailAccount).order_by(ConnectedEmailAccount.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

    async def get(self, account_id: UUID) -> ConnectedEmailAccount | None:
        return await self.session.get(ConnectedEmailAccount, account_id)

    async def get_default_active(self) -> ConnectedEmailAccount | None:
        statement = (
            select(ConnectedEmailAccount)
            .where(
                ConnectedEmailAccount.status == EmailAccountStatus.ACTIVE,
                ConnectedEmailAccount.is_default_sender.is_(True),
            )
            .order_by(ConnectedEmailAccount.created_at.asc())
            .limit(1)
        )
        return (await self.session.execute(statement)).scalars().first()

    async def upsert_connected(
        self,
        *,
        email_address: str,
        display_name: str | None,
        provider_account_id: str | None,
        scopes: tuple[str, ...],
        encrypted_access_token: str,
        encrypted_refresh_token: str,
        token_expires_at: datetime,
        connected_by: str,
        region_domain: str = "eu",
    ) -> ConnectedEmailAccount:
        email = email_address.strip().casefold()
        row = (
            (
                await self.session.execute(
                    select(ConnectedEmailAccount).where(
                        func.lower(ConnectedEmailAccount.email_address) == email
                    )
                )
            )
            .scalars()
            .first()
        )
        count = int(
            (await self.session.execute(select(func.count()).select_from(ConnectedEmailAccount))).scalar_one()
        )
        if row is None:
            row = ConnectedEmailAccount(
                id=uuid4(),
                provider=EmailProvider.ZOHO_MAIL,
                region_domain=region_domain,
                email_address=email,
                display_name=display_name,
                provider_account_id=provider_account_id,
                scopes=list(scopes),
                encrypted_access_token=encrypted_access_token,
                encrypted_refresh_token=encrypted_refresh_token,
                token_expires_at=token_expires_at,
                status=EmailAccountStatus.ACTIVE,
                is_default_sender=count == 0,
                connected_by=connected_by,
            )
            self.session.add(row)
        else:
            row.display_name = display_name
            row.provider_account_id = provider_account_id
            row.scopes = list(scopes)
            row.encrypted_access_token = encrypted_access_token
            row.encrypted_refresh_token = encrypted_refresh_token
            row.token_expires_at = token_expires_at
            row.status = EmailAccountStatus.ACTIVE
            row.last_error = None
            row.region_domain = region_domain
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def update_tokens(
        self,
        account_id: UUID,
        *,
        encrypted_access_token: str,
        encrypted_refresh_token: str | None,
        token_expires_at: datetime,
        scopes: tuple[str, ...] | None = None,
    ) -> ConnectedEmailAccount | None:
        row = await self.session.get(ConnectedEmailAccount, account_id)
        if row is None:
            return None
        row.encrypted_access_token = encrypted_access_token
        if encrypted_refresh_token:
            row.encrypted_refresh_token = encrypted_refresh_token
        row.token_expires_at = token_expires_at
        if scopes:
            row.scopes = list(scopes)
        row.status = EmailAccountStatus.ACTIVE
        row.last_error = None
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def mark_reauth_required(self, account_id: UUID, error: str) -> None:
        row = await self.session.get(ConnectedEmailAccount, account_id)
        if row is None:
            return
        row.status = EmailAccountStatus.REAUTH_REQUIRED
        row.last_error = error[:4000]
        await self.session.commit()

    async def mark_synced(
        self,
        account_id: UUID,
        *,
        synced_at: datetime,
        cursor: str | None,
    ) -> None:
        row = await self.session.get(ConnectedEmailAccount, account_id)
        if row is None:
            return
        row.last_synced_at = synced_at
        if cursor:
            row.sync_cursor = cursor[:64]
        row.status = EmailAccountStatus.ACTIVE
        row.last_error = None
        await self.session.commit()

    async def mark_error(self, account_id: UUID, error: str) -> None:
        row = await self.session.get(ConnectedEmailAccount, account_id)
        if row is None:
            return
        row.last_error = error[:4000]
        await self.session.commit()

    async def delete(self, account_id: UUID) -> ConnectedEmailAccount | None:
        row = await self.session.get(ConnectedEmailAccount, account_id)
        if row is None:
            return None
        await self.session.delete(row)
        await self.session.commit()
        return row

    async def message_counts(self) -> dict[UUID, int]:
        rows = (
            await self.session.execute(
                select(EmailMessage.account_id, func.count()).group_by(EmailMessage.account_id)
            )
        ).all()
        return {account_id: int(count) for account_id, count in rows if account_id is not None}


@dataclass(frozen=True, slots=True)
class EmailMessageView:
    id: UUID
    account_id: UUID | None
    provider_message_id: str
    provider_thread_id: str | None
    folder_id: str | None
    direction: str
    from_email: str
    from_name: str | None
    to_emails: tuple[str, ...]
    cc_emails: tuple[str, ...]
    subject: str
    snippet: str
    body_text: str | None
    received_at: datetime
    is_unread: bool
    has_attachments: bool
    attachments: tuple[dict[str, Any], ...]
    parsed_quote_json: dict[str, Any] | None
    quote_parse_status: str | None
    draft_offer_id: UUID | None
    draft_offer_number: str | None
    draft_offer_status: str | None
    matched_supplier_id: UUID | None
    matched_supplier_name: str | None
    matched_tender_id: UUID | None
    matched_tender_number: str | None
    created_at: datetime
    supplier_quote_id: UUID | None = None
    supplier_quote_reference: str | None = None
    supplier_quote_status: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "account_id": str(self.account_id) if self.account_id else None,
            "provider_message_id": self.provider_message_id,
            "provider_thread_id": self.provider_thread_id,
            "folder_id": self.folder_id,
            "direction": self.direction,
            "from_email": self.from_email,
            "from_name": self.from_name,
            "to_emails": list(self.to_emails),
            "cc_emails": list(self.cc_emails),
            "subject": self.subject,
            "snippet": self.snippet,
            "body_text": self.body_text,
            "received_at": self.received_at.isoformat(),
            "is_unread": self.is_unread,
            "has_attachments": self.has_attachments,
            "attachments": list(self.attachments),
            "parsed_quote": self.parsed_quote_json,
            "quote_parse_status": self.quote_parse_status,
            "draft_offer_id": str(self.draft_offer_id) if self.draft_offer_id else None,
            "draft_offer_number": self.draft_offer_number,
            "draft_offer_status": self.draft_offer_status,
            "supplier_quote_id": str(self.supplier_quote_id) if self.supplier_quote_id else None,
            "supplier_quote_reference": self.supplier_quote_reference,
            "supplier_quote_status": self.supplier_quote_status,
            "matched_supplier_id": (str(self.matched_supplier_id) if self.matched_supplier_id else None),
            "matched_supplier_name": self.matched_supplier_name,
            "matched_tender_id": str(self.matched_tender_id) if self.matched_tender_id else None,
            "matched_tender_number": self.matched_tender_number,
            "created_at": self.created_at.isoformat(),
        }


class EmailMessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_message(
        self,
        *,
        account_id: UUID,
        provider_message_id: str,
        provider_thread_id: str | None,
        folder_id: str | None,
        direction: EmailDirection,
        from_email: str,
        from_name: str | None,
        to_emails: tuple[str, ...],
        cc_emails: tuple[str, ...],
        subject: str,
        snippet: str,
        body_text: str | None,
        received_at: datetime,
        is_unread: bool,
        has_attachments: bool,
        matched_supplier_id: UUID | None,
        matched_tender_id: UUID | None,
        attachments: Sequence[Mapping[str, Any]] | None = None,
        commit: bool = True,
    ) -> EmailMessage:
        row = (
            (
                await self.session.execute(
                    select(EmailMessage).where(
                        EmailMessage.account_id == account_id,
                        EmailMessage.provider_message_id == provider_message_id,
                    )
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            row = EmailMessage(
                id=uuid4(),
                account_id=account_id,
                provider_message_id=provider_message_id,
                provider_thread_id=provider_thread_id,
                folder_id=folder_id,
                direction=direction,
                from_email=from_email,
                from_name=from_name,
                to_emails=list(to_emails),
                cc_emails=list(cc_emails),
                subject=subject,
                snippet=snippet,
                body_text=body_text,
                received_at=received_at,
                is_unread=is_unread,
                has_attachments=has_attachments,
                attachments_json=[dict(item) for item in attachments or ()],
                matched_supplier_id=matched_supplier_id,
                matched_tender_id=matched_tender_id,
            )
            self.session.add(row)
        else:
            row.provider_thread_id = provider_thread_id or row.provider_thread_id
            row.folder_id = folder_id or row.folder_id
            row.direction = direction
            row.from_email = from_email
            row.from_name = from_name
            row.to_emails = list(to_emails)
            row.cc_emails = list(cc_emails)
            row.subject = subject
            row.snippet = snippet
            row.body_text = body_text or row.body_text
            row.received_at = received_at
            row.is_unread = is_unread
            row.has_attachments = has_attachments
            if attachments is not None:
                row.attachments_json = [dict(item) for item in attachments]
            row.matched_supplier_id = matched_supplier_id or row.matched_supplier_id
            row.matched_tender_id = matched_tender_id or row.matched_tender_id
        if commit:
            await self.session.commit()
        else:
            await self.session.flush()
        return row

    async def update_attachments(
        self,
        message_id: UUID,
        attachments: Sequence[Mapping[str, Any]],
    ) -> None:
        """Replace the stored attachment metadata for one synced message."""

        row = await self.session.get(EmailMessage, message_id)
        if row is None:
            return
        row.attachments_json = [dict(item) for item in attachments]
        row.has_attachments = bool(attachments)
        await self.session.commit()

    async def update_body(self, message_id: UUID, body_text: str) -> None:
        """Store a fuller body fetched during a re-parse."""

        row = await self.session.get(EmailMessage, message_id)
        if row is None:
            return
        row.body_text = body_text
        row.snippet = body_text[:280]
        await self.session.commit()

    def _statement(
        self,
        *,
        account_id: UUID | None = None,
        tender_id: UUID | None = None,
        direction: EmailDirection | None = None,
        supplier_replies: bool = False,
        linked_only: bool = False,
        unlinked_only: bool = False,
        message_id: UUID | None = None,
        owner: str | None = None,
    ) -> Select[Any]:
        statement = (
            select(
                EmailMessage,
                Supplier.name.label("supplier_name"),
                Tender.tender_number.label("tender_number"),
                CustomerOfferORM.offer_number.label("draft_offer_number"),
                CustomerOfferORM.status.label("draft_offer_status"),
                SupplierQuoteORM.quote_reference.label("supplier_quote_reference"),
                SupplierQuoteORM.status.label("supplier_quote_status"),
            )
            .outerjoin(Supplier, Supplier.id == EmailMessage.matched_supplier_id)
            .outerjoin(Tender, Tender.id == EmailMessage.matched_tender_id)
            .outerjoin(CustomerOfferORM, CustomerOfferORM.id == EmailMessage.draft_offer_id)
            .outerjoin(SupplierQuoteORM, SupplierQuoteORM.id == EmailMessage.supplier_quote_id)
        )
        if message_id is not None:
            statement = statement.where(EmailMessage.id == message_id)
        if account_id is not None:
            statement = statement.where(
                or_(EmailMessage.account_id == account_id, EmailMessage.account_id.is_(None))
            )
        if tender_id is not None:
            statement = statement.where(EmailMessage.matched_tender_id == tender_id)
        if direction is not None:
            statement = statement.where(EmailMessage.direction == direction)
        if supplier_replies:
            statement = statement.where(
                EmailMessage.direction == EmailDirection.INBOUND,
                EmailMessage.matched_supplier_id.is_not(None),
                EmailMessage.matched_tender_id.is_not(None),
            )
        if linked_only:
            statement = statement.where(EmailMessage.matched_tender_id.is_not(None))
        if unlinked_only:
            statement = statement.where(
                EmailMessage.direction == EmailDirection.INBOUND,
                EmailMessage.matched_tender_id.is_(None),
            )
        if owner is not None:
            statement = statement.where(
                or_(
                    EmailMessage.matched_tender_id.is_(None),
                    Tender.owner.is_(None),
                    Tender.owner == owner,
                )
            )
        return cast(Select[Any], statement)

    async def list_messages(
        self,
        *,
        account_id: UUID | None = None,
        tender_id: UUID | None = None,
        direction: EmailDirection | None = None,
        supplier_replies: bool = False,
        linked_only: bool = False,
        unlinked_only: bool = False,
        message_id: UUID | None = None,
        owner: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EmailMessageView]:
        statement = (
            self._statement(
                account_id=account_id,
                tender_id=tender_id,
                direction=direction,
                supplier_replies=supplier_replies,
                linked_only=linked_only,
                unlinked_only=unlinked_only,
                message_id=message_id,
                owner=owner,
            )
            .order_by(EmailMessage.received_at.desc(), EmailMessage.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = cast(list[Any], (await self.session.execute(statement)).all())
        return [
            EmailMessageView(
                id=row[0].id,
                account_id=row[0].account_id,
                provider_message_id=row[0].provider_message_id,
                provider_thread_id=row[0].provider_thread_id,
                folder_id=row[0].folder_id,
                direction=row[0].direction.value
                if hasattr(row[0].direction, "value")
                else str(row[0].direction),
                from_email=row[0].from_email,
                from_name=row[0].from_name,
                to_emails=tuple(row[0].to_emails or ()),
                cc_emails=tuple(row[0].cc_emails or ()),
                subject=row[0].subject,
                snippet=row[0].snippet,
                body_text=row[0].body_text,
                received_at=row[0].received_at,
                is_unread=row[0].is_unread,
                has_attachments=row[0].has_attachments,
                attachments=tuple(row[0].attachments_json or ()),
                parsed_quote_json=row[0].parsed_quote_json,
                quote_parse_status=row[0].quote_parse_status,
                draft_offer_id=row[0].draft_offer_id,
                draft_offer_number=row[3],
                draft_offer_status=(
                    row[4].value if row[4] is not None and hasattr(row[4], "value") else row[4]
                ),
                matched_supplier_id=row[0].matched_supplier_id,
                matched_supplier_name=row[1],
                matched_tender_id=row[0].matched_tender_id,
                matched_tender_number=row[2],
                created_at=row[0].created_at,
                supplier_quote_id=row[0].supplier_quote_id,
                supplier_quote_reference=row[5],
                supplier_quote_status=(
                    row[6].value if row[6] is not None and hasattr(row[6], "value") else row[6]
                ),
            )
            for row in rows
        ]

    async def count_messages(
        self,
        *,
        account_id: UUID | None = None,
        tender_id: UUID | None = None,
        direction: EmailDirection | None = None,
        supplier_replies: bool = False,
        linked_only: bool = False,
        unlinked_only: bool = False,
        owner: str | None = None,
    ) -> int:
        statement = self._statement(
            account_id=account_id,
            tender_id=tender_id,
            direction=direction,
            supplier_replies=supplier_replies,
            linked_only=linked_only,
            unlinked_only=unlinked_only,
            owner=owner,
        ).subquery()
        return int((await self.session.execute(select(func.count()).select_from(statement))).scalar_one())

    async def get(self, message_id: UUID) -> EmailMessage | None:
        return await self.session.get(EmailMessage, message_id)

    async def update_quote_parse(
        self,
        message_id: UUID,
        *,
        parsed_quote_json: dict[str, Any] | None,
        quote_parse_status: str | None,
        draft_offer_id: UUID | None = None,
        supplier_quote_id: UUID | None = None,
        commit: bool = True,
    ) -> EmailMessage | None:
        row = await self.session.get(EmailMessage, message_id)
        if row is None:
            return None
        row.parsed_quote_json = parsed_quote_json
        row.quote_parse_status = quote_parse_status
        if draft_offer_id is not None:
            row.draft_offer_id = draft_offer_id
        if supplier_quote_id is not None:
            row.supplier_quote_id = supplier_quote_id
        if commit:
            await self.session.commit()
        else:
            await self.session.flush()
        return row

    async def latest_tender_for_thread(
        self,
        account_id: UUID,
        thread_id: str,
    ) -> UUID | None:
        statement = (
            select(EmailMessage.matched_tender_id)
            .where(
                EmailMessage.account_id == account_id,
                EmailMessage.provider_thread_id == thread_id,
                EmailMessage.matched_tender_id.is_not(None),
            )
            .order_by(EmailMessage.received_at.desc())
            .limit(1)
        )
        return (await self.session.execute(statement)).scalars().first()

    async def link_message(
        self,
        message_id: UUID,
        *,
        tender_id: UUID,
        supplier_id: UUID | None = None,
    ) -> EmailMessage | None:
        row = await self.session.get(EmailMessage, message_id)
        if row is None:
            return None
        row.matched_tender_id = tender_id
        if supplier_id is not None:
            row.matched_supplier_id = supplier_id
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def create_outbound_message(
        self,
        *,
        provider_message_id: str,
        provider_thread_id: str | None = None,
        folder_id: str | None = "sent",
        from_email: str,
        from_name: str | None = None,
        to_emails: tuple[str, ...],
        cc_emails: tuple[str, ...] = (),
        subject: str,
        body_text: str,
        matched_supplier_id: UUID | None = None,
        matched_tender_id: UUID | None = None,
        account_id: UUID | None = None,
    ) -> EmailMessage:
        """Persist an outbound message even when no mailbox account is connected."""

        now = datetime.now(UTC)
        row = EmailMessage(
            id=uuid4(),
            account_id=account_id,
            provider_message_id=provider_message_id,
            provider_thread_id=provider_thread_id,
            folder_id=folder_id,
            direction=EmailDirection.OUTBOUND,
            from_email=from_email,
            from_name=from_name,
            to_emails=list(to_emails),
            cc_emails=list(cc_emails),
            subject=subject,
            snippet=body_text[:280],
            body_text=body_text,
            received_at=now,
            is_unread=False,
            has_attachments=False,
            attachments_json=[],
            matched_supplier_id=matched_supplier_id,
            matched_tender_id=matched_tender_id,
            created_at=now,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def mark_read(self, message_id: UUID) -> EmailMessage | None:
        row = await self.session.get(EmailMessage, message_id)
        if row is None:
            return None
        if row.is_unread:
            row.is_unread = False
            await self.session.commit()
        return row

    async def count_supplier_replies(self) -> int:
        return await self.count_messages(supplier_replies=True)


def utcnow() -> datetime:
    return datetime.now(UTC)
