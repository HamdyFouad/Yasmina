"""Live PostgreSQL test for encrypted mailbox sync, linking and sending."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import (
    Currency,
    EmailAccountStatus,
    ProcurementProcedure,
    TenderSourceFormat,
    TenderStatus,
)
from src.models.orm import Supplier, Tender
from src.repositories.email_repository import EmailAccountRepository
from src.repositories.notification_repository import NotificationRepository
from src.services.email_accounts import EmailAccountService
from src.services.email_oauth import (
    EmailTokenCipher,
    ZohoFolder,
    ZohoMessageContent,
    ZohoMessageSummary,
)

DATABASE_URL = os.getenv("YASMINA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="set YASMINA_TEST_DATABASE_URL to run PostgreSQL integration tests",
)


def settings() -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        app_env="test",
        jwt_secret_key="email-sync-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
        app_secret_key="email-sync-state-secret",
        email_token_encryption_key="email-sync-token-secret",
    )


class FakeOAuth:
    async def refresh(self, refresh_token: str):  # type: ignore[no-untyped-def]
        raise AssertionError("refresh must not be needed in this test")


class FakeMail:
    def __init__(self, tender_number: str) -> None:
        self.tender_number = tender_number
        self.sent: list[dict[str, object]] = []

    async def folders(self, token: str, account_id: str):  # type: ignore[no-untyped-def]
        return [
            ZohoFolder(folder_id="inbox", name="Inbox", folder_type="inbox"),
            ZohoFolder(folder_id="sent", name="Sent", folder_type="sent"),
        ]

    async def messages(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        *,
        folder_id: str | None = None,
        limit: int = 50,
        start: int = 1,
    ):
        if folder_id != "inbox":
            return []
        return [
            ZohoMessageSummary(
                message_id="in-1",
                thread_id="thread-1",
                folder_id="inbox",
                from_email="supplier@example.de",
                from_name="Supplier",
                to_emails=("sales@oneeuro.net",),
                cc_emails=(),
                subject=f"RFQ {self.tender_number}",
                summary="We can offer this.",
                received_at=datetime.now(UTC),
                is_unread=True,
                has_attachments=False,
            )
        ]

    async def message_content(  # type: ignore[no-untyped-def]
        self, token: str, account_id: str, message_id: str
    ):
        return ZohoMessageContent(
            message_id=message_id,
            html="<p>We can offer this. <b>Net 30</b></p>",
            text=None,
            subject=f"RFQ {self.tender_number}",
        )

    async def send(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.sent.append({"kind": "send", **kwargs})
        return {"messageId": "out-1"}

    async def reply(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.sent.append({"kind": "reply", **kwargs})
        return {"messageId": "out-2"}


async def test_email_sync_send_and_linking() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    supplier_id = uuid4()
    tender_id = uuid4()
    account_id = None
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"EMAIL-SUP-{suffix}",
                email="supplier@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-EMAIL-{suffix}",
                title="Hygiene supplies",
                client_name="Stadt Muster",
                procedure=ProcurementProcedure.OPEN_PROCEDURE,
                source_format=TenderSourceFormat.PORTAL,
                submission_deadline=datetime.now(UTC) + timedelta(days=10),
                currency=Currency.EUR,
                status=TenderStatus.PUBLISHED,
                vat_rate=Decimal("0.1900"),
                cpv_codes=["33760000"],
                metadata_json={},
            )
            session.add_all([supplier, tender])
            await session.commit()

            cipher = EmailTokenCipher.from_settings(config)
            accounts = EmailAccountRepository(session)
            account = await accounts.upsert_connected(
                email_address="sales@oneeuro.net",
                display_name="Sales",
                provider_account_id="42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            mail = FakeMail(tender.tender_number)
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
            )
            result = await service.sync_account(account.id, actor="test")
            assert result.stored == 1
            assert result.supplier_linked == 1
            assert result.tender_linked == 1

            messages = await service.messages.list_messages(tender_id=tender_id)
            assert len(messages) == 1
            assert messages[0].direction == "inbound"
            assert messages[0].matched_supplier_id == supplier_id
            assert messages[0].matched_tender_id == tender_id
            assert "Net 30" in (messages[0].body_text or "")
            alerts = (await NotificationRepository(session).notifications())["alerts"]
            assert any(alert["id"] == "supplier-replies" for alert in alerts)

            sent = await service.send_message(
                account.id,
                to_emails=("supplier@example.de",),
                subject=f"Re: TENDER-EMAIL-{suffix}",
                body_text="Thank you for the offer.",
                actor="test",
                tender_id=tender_id,
            )
            assert sent.direction == "outbound"
            assert sent.matched_supplier_id == supplier_id
            assert sent.matched_tender_id == tender_id
            assert mail.sent[0]["kind"] == "send"

            refreshed = await accounts.get(account.id)
            assert refreshed is not None
            assert refreshed.status is EmailAccountStatus.ACTIVE
            assert refreshed.encrypted_access_token != "access-1"
            assert cipher.decrypt(refreshed.encrypted_access_token) == "access-1"

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()
