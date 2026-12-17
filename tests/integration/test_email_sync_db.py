"""Live PostgreSQL test for encrypted mailbox sync, linking and sending."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from sqlalchemy import delete, select

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.integrations.clamav_client import ClamAVResult
from src.models.enums import (
    AuditEventType,
    Currency,
    EmailAccountStatus,
    EmailDirection,
    ProcurementProcedure,
    SupplierQuoteStatus,
    TenderSourceFormat,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.orm import (
    AuditLog,
    CustomerOffer,
    Supplier,
    SupplierQuote,
    Tender,
    TenderItem,
)
from src.models.orm import (
    EmailMessage as EmailMessageORM,
)
from src.repositories.email_repository import EmailAccountRepository
from src.repositories.notification_repository import NotificationRepository
from src.repositories.supplier_quote_repository import SupplierQuoteRepository
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailReparseError,
)
from src.services.email_oauth import (
    EmailTokenCipher,
    OAuthToken,
    ZohoAttachment,
    ZohoFolder,
    ZohoMailError,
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
        include_sent: bool = True,
        include_to: bool = True,
        include_archive: bool = False,
    ):
        if start > 1:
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
        self,
        token: str,
        account_id: str,
        message_id: str,
        *,
        folder_id: str | None = None,
    ):
        return ZohoMessageContent(
            message_id=message_id,
            html="<p>We can offer this. <b>Net 30</b></p>",
            text=None,
            subject=f"RFQ {self.tender_number}",
        )

    async def attachment_info(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        return []

    async def download_attachment(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        raise AssertionError("no attachment expected")

    async def send(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.sent.append({"kind": "send", **kwargs})
        return {"messageId": "out-1"}

    async def reply(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.sent.append({"kind": "reply", **kwargs})
        return {"messageId": "out-2"}


async def test_sync_survives_a_failed_supplier_quote_without_masking_the_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing quote upsert must not expire ORM state and crash the sync loop."""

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
                name=f"SYNC-FAIL-SUP-{suffix}",
                email="supplier@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-SYNC-FAIL-{suffix}",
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
                email_address=f"sales+fail-{suffix}@oneeuro.net",
                display_name="Sync failure",
                provider_account_id=f"fail-{suffix}",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=FakeMail(tender.tender_number),  # type: ignore[arg-type]
                cipher=cipher,
            )

            async def failing_quote(*args: object, **kwargs: object) -> None:
                raise ValueError("supplier quote validation failed")

            monkeypatch.setattr(service, "_parse_and_upsert_supplier_quote", failing_quote)

            result = await service.sync_account(account.id, actor="test")

            assert result.account_id == account.id
            assert result.fetched == 1
            synced = await accounts.get(account.id)
            assert synced is not None
            assert synced.last_synced_at is not None
            # The message stays durable (it was committed before drafting) but
            # the failed draft is rolled back and the sync loop continues.
            messages = await service.messages.list_messages(tender_id=tender_id)
            assert len(messages) == 1
            assert messages[0].matched_tender_id == tender_id
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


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


class QuoteFakeMail(FakeMail):
    def __init__(self, tender_number: str, *, from_email: str = "supplier@example.de") -> None:
        super().__init__(tender_number)
        self.started_at = datetime.now(UTC)
        self.calls = 0
        self.from_email = from_email

    async def messages(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        *,
        folder_id: str | None = None,
        limit: int = 50,
        start: int = 1,
        include_sent: bool = True,
        include_to: bool = True,
        include_archive: bool = False,
    ):
        if start > 1:
            return []
        self.calls += 1
        return [
            ZohoMessageSummary(
                message_id="quote-in-1",
                thread_id="quote-thread-1",
                folder_id="inbox",
                from_email=self.from_email,
                from_name="Supplier",
                to_emails=("sales@oneeuro.net",),
                cc_emails=(),
                subject=f"Re: RFQ {self.tender_number}",
                summary="Please find our quotation.",
                received_at=self.started_at + timedelta(seconds=self.calls),
                is_unread=True,
                has_attachments=False,
            )
        ]

    async def message_content(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        message_id: str,
        *,
        folder_id: str | None = None,
    ):
        return ZohoMessageContent(
            message_id=message_id,
            html=(
                "<div><p>Guten Tag,</p>"
                "<p>Angebotsnummer: Q-4711</p>"
                "<table><tr><th>Pos.</th><th>Artikel</th><th>Verkaufseinheit (VE)</th>"
                "<th>Preis je VE</th><th>MOQ</th><th>Lieferzeit</th></tr>"
                "<tr><td>1</td><td>Toilettenpapier 3-lagig</td><td>Karton</td>"
                "<td>25,60 €</td><td>5 Kartons</td><td>5–7 Werktage</td></tr></table>"
                "<p>Zahlungsbedingungen: 14 Tage netto.</p>"
                "<p>Angebotsgültigkeit: 14.12.2026.</p></div>"
            ),
            text=None,
            subject=f"Re: RFQ {self.tender_number}",
        )


async def test_email_sync_creates_one_draft_offer_for_extracted_quote() -> None:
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
                name=f"QUOTE-SUP-{suffix}",
                email="supplier@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-QUOTE-{suffix}",
                title="Hygiene paper",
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
            item = TenderItem(
                tender_id=tender_id,
                position_number="1",
                short_text="Toilettenpapier 3-lagig",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
            )
            session.add_all([supplier, tender, item])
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
            mail = QuoteFakeMail(tender.tender_number)
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
            )

            first = await service.sync_account(account.id, actor="test")
            assert first.quotes_extracted == 1
            assert first.supplier_quotes_created == 1
            assert first.draft_offers_created == 0

            messages = await service.messages.list_messages(tender_id=tender_id)
            assert len(messages) == 1
            message = messages[0]
            assert message.quote_parse_status == "extracted"
            assert message.parsed_quote_json is not None
            assert message.parsed_quote_json["line_items"][0]["unit_price_net"] == "25.6"
            assert message.draft_offer_id is None
            assert message.supplier_quote_id is not None
            assert message.supplier_quote_reference is not None
            assert message.supplier_quote_status == "RECEIVED"

            quotes = SupplierQuoteRepository(session)
            stored_quote = await quotes.get(message.supplier_quote_id)
            assert stored_quote is not None
            assert stored_quote.status is SupplierQuoteStatus.RECEIVED
            assert stored_quote.tender_id == tender_id
            assert stored_quote.total_net == Decimal("256.00")
            assert stored_quote.lines[0].quantity == Decimal("10.0000")
            assert stored_quote.lines[0].unit is UnitOfMeasure.KARTON
            assert stored_quote.lines[0].unit_price_net == Decimal("25.6000")
            assert stored_quote.valid_until == date(2026, 12, 14)
            assert stored_quote.payment_terms == "14 Tage netto."
            assert stored_quote.raw_extraction.get("source") == "email"
            assert stored_quote.raw_extraction.get("email_message_id") == str(message.id)

            audit_rows = (
                (
                    await session.execute(
                        select(AuditLog).where(
                            AuditLog.event_type == AuditEventType.SUPPLIER_QUOTE_INGESTED,
                            AuditLog.entity_id == str(stored_quote.id),
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(audit_rows) == 1

            second = await service.sync_account(account.id, actor="test")
            assert second.quotes_extracted == 1
            assert second.supplier_quotes_created == 0
            quotes_after = (
                (await session.execute(select(SupplierQuote).where(SupplierQuote.tender_id == tender_id)))
                .scalars()
                .all()
            )
            assert len(quotes_after) == 1
            offers_after = (
                (await session.execute(select(CustomerOffer).where(CustomerOffer.tender_id == tender_id)))
                .scalars()
                .all()
            )
            assert len(offers_after) == 0

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
            await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
                await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


async def test_unlinked_inbound_message_can_be_linked_and_parsed_with_pack_tiers() -> None:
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
                name=f"LINK-SUP-{suffix}",
                email="supplier@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-LINK-{suffix}",
                title="Hygiene paper",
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
            item = TenderItem(
                tender_id=tender_id,
                position_number="1",
                short_text="Toilettenpapier 3-lagig",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
            )
            session.add_all([supplier, tender, item])
            await session.commit()

            cipher = EmailTokenCipher.from_settings(config)
            accounts = EmailAccountRepository(session)
            account = await accounts.upsert_connected(
                email_address="sales@oneeuro.net",
                display_name="Sales",
                provider_account_id=None,
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=FakeMail(tender.tender_number),  # type: ignore[arg-type]
                cipher=cipher,
            )
            body = (
                "Incoterms: DAP\n"
                "Zahlungsbedingungen: 14 Tage netto.\n"
                "Pos. | Artikel | Menge | VE | Preis je VE | Pack size | Staffelpreis\n"
                "1 | Toilettenpapier 3-lagig | 10 | Karton | 25,60 | 64 | "
                "Ab 30 Kartons: 24,32\n"
            )
            row = await service.messages.upsert_message(
                account_id=account.id,
                provider_message_id=f"unlinked-{suffix}",
                provider_thread_id=None,
                folder_id="inbox",
                direction=EmailDirection.INBOUND,
                from_email="supplier@example.de",
                from_name="Supplier",
                to_emails=("sales@oneeuro.net",),
                cc_emails=(),
                subject="Supplier offer without tender number",
                snippet=body[:280],
                body_text=body,
                received_at=datetime.now(UTC),
                is_unread=True,
                has_attachments=False,
                matched_supplier_id=None,
                matched_tender_id=None,
            )

            view, created, extracted = await service.link_message_to_tender(
                row.id,
                tender_id=tender_id,
                actor="test",
            )

            assert extracted is True
            assert created is True
            assert view.matched_tender_id == tender_id
            assert view.matched_supplier_id == supplier_id
            assert view.supplier_quote_id is not None
            assert view.matched_tender_number == tender.tender_number
            stored_quote = await SupplierQuoteRepository(session).get(view.supplier_quote_id)
            assert stored_quote is not None
            assert stored_quote.tender_id == tender_id
            assert stored_quote.incoterms == "DAP"
            assert stored_quote.payment_terms == "14 Tage netto."
            line = stored_quote.lines[0]
            assert line.pack_size == 64
            assert line.unit is UnitOfMeasure.KARTON
            assert line.unit_price_net == Decimal("25.6000")
            assert line.tiers[0].min_quantity == Decimal("30.0000")
            assert line.tiers[0].unit_price_net == Decimal("24.3200")

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


class FailingMail:
    async def messages(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        raise ZohoMailError(
            "Zoho Mail API returned 403 (FORBIDDEN): scope denied",
            status_code=403,
            error_code="FORBIDDEN",
        )


async def test_email_sync_persists_last_error_and_raises_service_error() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    account_id = None
    try:
        async with factory() as session:
            cipher = EmailTokenCipher.from_settings(config)
            accounts = EmailAccountRepository(session)
            account = await accounts.upsert_connected(
                email_address=f"sales+fail-{suffix}@oneeuro.net",
                display_name="Sales fail",
                provider_account_id="fail-42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=FailingMail(),  # type: ignore[arg-type]
                cipher=cipher,
            )
            with pytest.raises(EmailAccountServiceError, match="Mailbox sync failed"):
                await service.sync_account(account.id, actor="test")
            refreshed = await accounts.get(account.id)
            assert refreshed is not None
            assert refreshed.last_error is not None
            assert "403" in refreshed.last_error
            assert "FORBIDDEN" in refreshed.last_error
            await accounts.delete(account.id)
            account_id = None
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.commit()
        await dispose_engine()


class AttachmentMail(QuoteFakeMail):
    def __init__(
        self,
        tender_number: str,
        *,
        filename: str = "quote.csv",
        payload: bytes | None = None,
        from_email: str = "supplier@example.de",
        body_text: str = "Please see the attached quotation.",
    ) -> None:
        super().__init__(tender_number, from_email=from_email)
        self.downloaded = 0
        self.filename = filename
        self.payload = payload
        self.body_text = body_text

    async def messages(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        *,
        folder_id: str | None = None,
        limit: int = 50,
        start: int = 1,
        include_sent: bool = True,
        include_to: bool = True,
        include_archive: bool = False,
    ):
        rows = await super().messages(
            token,
            account_id,
            folder_id=folder_id,
            limit=limit,
            start=start,
            include_sent=include_sent,
            include_to=include_to,
            include_archive=include_archive,
        )
        return [
            ZohoMessageSummary(
                message_id=row.message_id,
                thread_id=row.thread_id,
                folder_id=row.folder_id,
                from_email=row.from_email,
                from_name=row.from_name,
                to_emails=row.to_emails,
                cc_emails=row.cc_emails,
                subject=row.subject,
                summary=row.summary,
                received_at=row.received_at,
                is_unread=row.is_unread,
                has_attachments=True,
            )
            for row in rows
        ]

    async def message_content(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        message_id: str,
        *,
        folder_id: str | None = None,
    ):
        return ZohoMessageContent(
            message_id=message_id,
            html=None,
            text=self.body_text,
            subject=f"Re: RFQ {self.tender_number}",
        )

    async def attachment_info(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        return [ZohoAttachment(attachment_id="a-1", name=self.filename, size=120)]

    async def download_attachment(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.downloaded += 1
        if self.payload is not None:
            return self.payload
        return b'Pos.,Artikel,Menge,VE,Preis je VE\n1,Toilettenpapier 3-lagig,10,Karton,"12,50"\n'


class FailableAttachmentMail(AttachmentMail):
    def __init__(self, tender_number: str, **kwargs: object) -> None:
        super().__init__(tender_number, **kwargs)  # type: ignore[arg-type]
        self.fail_content = False

    async def message_content(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        message_id: str,
        *,
        folder_id: str | None = None,
    ):
        if self.fail_content:
            raise ZohoMailError("Zoho Mail network unavailable")
        return await super().message_content(
            token,
            account_id,
            message_id,
            folder_id=folder_id,
        )

    async def attachment_info(  # type: ignore[no-untyped-def]
        self, *args: object, **kwargs: object
    ):
        if self.fail_content:
            raise ZohoMailError("Zoho Mail attachment endpoint unavailable")
        return await super().attachment_info(*args, **kwargs)


class FakeScanner:
    async def scan_bytes(self, data: bytes) -> ClamAVResult:
        assert data
        return ClamAVResult(clean=True, signature=None, raw="OK")


def _quote_pdf_bytes() -> bytes:
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4)
    table = Table(
        [
            ["Pos.", "Artikel", "Menge", "Preis je VE", "Lieferzeit"],
            ["1", "Toilettenpapier, 3-lagig", "10", "25,60", "5-7 Werktage"],
            ["2", "Kosmetiktücher, 2-lagig", "6", "21,00", "5-7 Werktage"],
        ],
        colWidths=[30, 180, 50, 70, 80],
    )
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    document.build([table])
    return buffer.getvalue()


async def test_email_sync_scans_attachment_and_extracts_quote() -> None:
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
                name=f"ATTACH-SUP-{suffix}",
                email="supplier@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-ATTACH-{suffix}",
                title="Hygiene paper",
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
                email_address=f"sales+attach-{suffix}@oneeuro.net",
                display_name="Sales attach",
                provider_account_id="attach-42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            mail = AttachmentMail(tender.tender_number)
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
                scanner=FakeScanner(),  # type: ignore[arg-type]
            )
            result = await service.sync_account(account.id, actor="test")
            assert result.attachments_scanned == 1
            assert result.quotes_extracted == 1
            assert result.supplier_quotes_created == 1
            assert result.draft_offers_created == 0
            assert mail.downloaded == 1

            messages = await service.messages.list_messages(tender_id=tender_id)
            assert len(messages) == 1
            parsed = messages[0].parsed_quote_json
            assert parsed is not None
            assert parsed["line_items"][0]["quantity"] == "10"
            assert parsed["line_items"][0]["unit_price_net"] == "12.5"
            assert messages[0].supplier_quote_id is not None
            assert messages[0].draft_offer_id is None

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
            await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
                await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


class ThreadReplyPdfMail:
    """Thread where the first reply quotes in the body and the second attaches a PDF."""

    def __init__(self, tender_number: str) -> None:
        self.tender_number = tender_number
        self.downloaded: list[str] = []
        self.now = datetime.now(UTC)

    def _summary(
        self,
        message_id: str,
        *,
        received_at: datetime,
        has_attachments: bool,
    ) -> ZohoMessageSummary:
        return ZohoMessageSummary(
            message_id=message_id,
            thread_id="thread-quote-1",
            folder_id="inbox",
            from_email="thread-supplier@example.de",
            from_name="Thread Supplier",
            to_emails=("sales+thread@oneeuro.net",),
            cc_emails=(),
            subject=f"Re: RFQ {self.tender_number}",
            summary="Updated quotation",
            received_at=received_at,
            is_unread=True,
            has_attachments=has_attachments,
        )

    async def messages(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        start = int(kwargs.get("start") or 1)
        if start > 1:
            return []
        return [
            self._summary(
                "quote-reply-2",
                received_at=self.now,
                has_attachments=True,
            ),
            self._summary(
                "quote-reply-1",
                received_at=self.now - timedelta(hours=1),
                has_attachments=False,
            ),
        ]

    async def message_content(
        self,
        token: str,
        account_id: str,
        message_id: str,
        *,
        folder_id: str | None = None,
    ):
        if message_id == "quote-reply-1":
            return ZohoMessageContent(
                message_id=message_id,
                html=None,
                text=(
                    "Pos. | Artikel | Menge | Preis je VE\n"
                    "1 | Toilettenpapier 3-lagig | 10 | 10,00\n"
                    "Lieferzeit: 10 Werktage\n"
                ),
                subject=f"Re: RFQ {self.tender_number}",
            )
        return ZohoMessageContent(
            message_id=message_id,
            html=None,
            text="Please find our updated quotation in the attached PDF.",
            subject=f"Re: RFQ {self.tender_number}",
        )

    async def attachment_info(
        self,
        token: str,
        account_id: str,
        folder_id: str,
        message_id: str,
    ):
        if message_id != "quote-reply-2":
            return []
        return [ZohoAttachment(attachment_id="pdf-1", name="updated-quote.pdf", size=2048)]

    async def download_attachment(
        self,
        token: str,
        account_id: str,
        folder_id: str,
        message_id: str,
        attachment_id: str,
    ):
        self.downloaded.append(f"{message_id}:{attachment_id}")
        return _quote_pdf_bytes()


async def test_thread_reply_pdf_is_extracted_and_supersedes_the_earlier_draft() -> None:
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
                name=f"THREAD-SUP-{suffix}",
                email="thread-supplier@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-THREAD-{suffix}",
                title="Hygiene paper",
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
                email_address=f"sales+thread-{suffix}@oneeuro.net",
                display_name="Sales thread",
                provider_account_id="thread-42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            mail = ThreadReplyPdfMail(tender.tender_number)
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
                scanner=FakeScanner(),  # type: ignore[arg-type]
            )

            result = await service.sync_account(account.id, actor="test")

            assert result.fetched == 2
            assert result.stored == 2
            assert result.attachments_scanned == 1
            assert result.quotes_extracted == 2
            assert result.supplier_quotes_created == 2
            assert result.draft_offers_created == 0
            assert mail.downloaded == ["quote-reply-2:pdf-1"]

            messages = await service.messages.list_messages(tender_id=tender_id)
            by_provider = {view.provider_message_id: view for view in messages}
            first = by_provider["quote-reply-1"]
            second = by_provider["quote-reply-2"]
            assert first.supplier_quote_id is not None
            assert second.supplier_quote_id is not None
            assert second.supplier_quote_id != first.supplier_quote_id

            parsed = second.parsed_quote_json
            assert parsed is not None
            assert parsed["line_items"][0]["unit_price_net"] == "25.6"
            assert any(
                evidence.startswith("PDF attachment: updated-quote.pdf")
                for evidence in parsed["source_evidence"]
            )

            updated_quote = await SupplierQuoteRepository(session).get(second.supplier_quote_id)
            assert updated_quote is not None
            assert updated_quote.supplier_id == supplier_id
            assert updated_quote.raw_extraction.get("source") == "email"
            assert updated_quote.raw_extraction.get("email_message_id") == str(second.id)
            assert "updated-quote.pdf" in (updated_quote.source_document or "")

            reparse_view, created, extracted = await service.reparse_message(second.id, actor="test")
            assert created is False
            assert extracted is True
            assert reparse_view.supplier_quote_id == updated_quote.id
            quote_ids = (
                (await session.execute(select(SupplierQuote.id).where(SupplierQuote.tender_id == tender_id)))
                .scalars()
                .all()
            )
            assert len(quote_ids) == 2

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
            account_id = None
            await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


class RefreshingOAuth:
    def __init__(self) -> None:
        self.calls = 0

    async def refresh(self, refresh_token: str):  # type: ignore[no-untyped-def]
        self.calls += 1
        return OAuthToken(
            access_token="access-2",
            refresh_token="refresh-2",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
        )


async def test_email_sync_extracts_pdf_attachment_quote_into_draft_offer() -> None:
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
                name=f"PDF-SUP-{suffix}",
                email=f"pdf-supplier-{suffix}@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-PDF-{suffix}",
                title="Hygiene paper",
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
                email_address=f"sales+pdf-{suffix}@oneeuro.net",
                display_name="Sales pdf",
                provider_account_id="pdf-42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            mail = AttachmentMail(
                tender.tender_number,
                filename="angebot-1778283.pdf",
                payload=_quote_pdf_bytes(),
                from_email=f"pdf-supplier-{suffix}@example.de",
            )
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
                scanner=FakeScanner(),  # type: ignore[arg-type]
            )

            result = await service.sync_account(account.id, actor="test")

            assert result.attachments_scanned == 1
            assert result.quotes_extracted == 1
            assert result.supplier_quotes_created == 1
            assert result.draft_offers_created == 0
            assert mail.downloaded == 1

            messages = await service.messages.list_messages(tender_id=tender_id)
            assert len(messages) == 1
            message = messages[0]
            assert len(message.attachments) == 1
            attachment_meta = message.attachments[0]
            assert attachment_meta["filename"] == "angebot-1778283.pdf"
            assert attachment_meta["text_status"] == "extracted"
            assert attachment_meta["scan_status"] == "clean"
            assert attachment_meta["text_chars"] > 0
            assert attachment_meta["content_type"] == "application/pdf"
            fetched_attachment = await service.attachment_bytes(
                message.id,
                "a-1",
                actor="test",
            )
            assert fetched_attachment.data.startswith(b"%PDF")
            assert fetched_attachment.filename == "angebot-1778283.pdf"
            parsed = message.parsed_quote_json
            assert parsed is not None
            assert len(parsed["line_items"]) >= 2
            assert parsed["line_items"][0]["unit_price_net"] == "25.6"
            assert any(
                evidence.startswith("PDF attachment: angebot-1778283.pdf")
                for evidence in parsed["source_evidence"]
            )
            assert message.supplier_quote_id is not None
            assert message.draft_offer_id is None

            stored_sq = await SupplierQuoteRepository(session).get(message.supplier_quote_id)
            assert stored_sq is not None
            assert stored_sq.supplier_id == supplier_id
            assert stored_sq.supplier_name == f"PDF-SUP-{suffix}"
            assert stored_sq.supplier_contact_email == f"pdf-supplier-{suffix}@example.de"
            assert stored_sq.raw_extraction.get("email_message_id") == str(message.id)
            assert "angebot-1778283.pdf" in (stored_sq.source_document or "")

            view, created, extracted = await service.reparse_message(message.id, actor="test")
            assert created is False
            assert extracted is True
            assert view.matched_supplier_name == f"PDF-SUP-{suffix}"
            assert view.supplier_quote_id == stored_sq.id
            quote_ids = (
                (await session.execute(select(SupplierQuote.id).where(SupplierQuote.tender_id == tender_id)))
                .scalars()
                .all()
            )
            assert len(quote_ids) == 1

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
            await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


class RetryAfter401Mail:
    def __init__(self) -> None:
        self.attempts = 0

    async def messages(self, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        self.attempts += 1
        if self.attempts == 1:
            raise ZohoMailError("Zoho Mail API returned 401 (INVALID_TOKEN)", status_code=401)
        return []


async def test_email_sync_refreshes_after_a_401_and_retries() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    account_id = None
    try:
        async with factory() as session:
            cipher = EmailTokenCipher.from_settings(config)
            accounts = EmailAccountRepository(session)
            account = await accounts.upsert_connected(
                email_address=f"sales+retry-{suffix}@oneeuro.net",
                display_name="Sales retry",
                provider_account_id="retry-42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            oauth = RefreshingOAuth()
            mail = RetryAfter401Mail()
            service = EmailAccountService(
                session,
                config,
                oauth=oauth,  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
            )
            result = await service.sync_account(account.id, actor="test")
            assert result.fetched == 0
            assert oauth.calls == 1
            assert mail.attempts == 2
            refreshed = await accounts.get(account.id)
            assert refreshed is not None
            assert cipher.decrypt(refreshed.encrypted_access_token) == "access-2"
            assert refreshed.last_error is None
            await accounts.delete(account.id)
            account_id = None
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.commit()
        await dispose_engine()


def _scan_only_pdf() -> bytes:
    buffer = BytesIO()
    document = canvas.Canvas(buffer, pagesize=A4)
    document.rect(72, 700, 200, 50, stroke=1, fill=0)
    document.showPage()
    document.save()
    return buffer.getvalue()


async def test_email_sync_records_scanned_pdf_status_and_keeps_full_body() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    supplier_id = uuid4()
    tender_id = uuid4()
    account_id = None
    long_body = (
        "Vielen Dank fuer Ihre Anfrage.\n" + ("Wir liefern die Ware gerne.\n" * 120) + "Freundliche Gruesse"
    )
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"SCAN-SUP-{suffix}",
                email=f"scan-supplier-{suffix}@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-SCAN-{suffix}",
                title="Hygiene paper",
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
                email_address=f"sales+scan-{suffix}@oneeuro.net",
                display_name="Sales scan",
                provider_account_id="scan-42",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            mail = AttachmentMail(
                tender.tender_number,
                filename="scan.pdf",
                payload=_scan_only_pdf(),
                from_email=f"scan-supplier-{suffix}@example.de",
                body_text=long_body,
            )
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
                scanner=FakeScanner(),  # type: ignore[arg-type]
            )

            result = await service.sync_account(account.id, actor="test")
            assert result.attachments_scanned == 1
            assert result.quotes_extracted == 0

            messages = await service.messages.list_messages(tender_id=tender_id)
            assert len(messages) == 1
            message = messages[0]
            assert message.quote_parse_status == "no_quote_found"
            assert message.has_attachments is True
            assert len(message.attachments) == 1
            entry = message.attachments[0]
            assert entry["filename"] == "scan.pdf"
            assert entry["text_status"] == "no_text"
            assert "no text layer" in entry["error"]
            assert message.body_text == long_body
            assert len(message.body_text or "") > 1000
            assert (message.body_text or "").endswith("Freundliche Gruesse")

            view, created, extracted = await service.reparse_message(message.id, actor="test")
            assert created is False
            assert extracted is False
            assert view.quote_parse_status == "no_quote_found"
            assert len(view.attachments) == 1
            assert view.attachments[0]["text_status"] == "no_text"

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


async def test_reparse_preserves_extracted_pdf_quote_when_zoho_fetch_fails() -> None:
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
                name=f"REPARSE-SUP-{suffix}",
                email=f"reparse-supplier-{suffix}@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"TENDER-REPARSE-{suffix}",
                title="Hygiene paper",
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
                email_address=f"sales+reparse-{suffix}@oneeuro.net",
                display_name="Sales reparse",
                provider_account_id=f"reparse-{suffix}",
                scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
                encrypted_access_token=cipher.encrypt("access-1"),
                encrypted_refresh_token=cipher.encrypt("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                connected_by="admin",
            )
            account_id = account.id
            mail = FailableAttachmentMail(
                tender.tender_number,
                filename="angebot.pdf",
                payload=_quote_pdf_bytes(),
                from_email=f"reparse-supplier-{suffix}@example.de",
                body_text="Please find the attached quotation.",
            )
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=mail,  # type: ignore[arg-type]
                cipher=cipher,
                scanner=FakeScanner(),  # type: ignore[arg-type]
            )

            synced = await service.sync_account(account.id, actor="test")
            assert synced.quotes_extracted == 1
            messages = await service.messages.list_messages(tender_id=tender_id)
            message = messages[0]
            original_parsed = dict(message.parsed_quote_json or {})
            original_quote_id = message.supplier_quote_id
            assert message.attachments[0]["text_status"] == "extracted"

            mail.fail_content = True
            outcome = await service.reparse_message(message.id, actor="test")
            assert outcome.extracted is True
            assert outcome.created is False
            assert outcome.updated is False
            assert outcome.skipped_reason == "attachment_refresh_failed"
            assert outcome.warning is not None
            assert "kept the previous quote" in outcome.warning
            assert outcome.view.supplier_quote_id == original_quote_id

            reloaded = (await service.messages.list_messages(message_id=message.id, limit=1))[0]
            assert reloaded.quote_parse_status == "extracted"
            assert reloaded.parsed_quote_json == original_parsed
            assert reloaded.attachments[0]["text_status"] == "extracted"

            mail.fail_content = False
            sent = await service.send_message(
                account.id,
                to_emails=("supplier@example.de",),
                subject=f"Re: {tender.tender_number}",
                body_text="Thank you for the offer.",
                actor="test",
                tender_id=tender_id,
            )
            assert sent.direction == "outbound"
            with pytest.raises(EmailReparseError, match="inbound"):
                await service.reparse_message(sent.id, actor="test")

            await accounts.delete(account.id)
            account_id = None
            await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
            await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        if account_id is not None:
            async with factory() as session:
                await EmailAccountRepository(session).delete(account_id)
                await session.execute(delete(SupplierQuote).where(SupplierQuote.tender_id == tender_id))
                await session.execute(delete(CustomerOffer).where(CustomerOffer.tender_id == tender_id))
                await session.execute(delete(Tender).where(Tender.id == tender_id))
                await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
                await session.commit()
        await dispose_engine()


async def test_record_outbound_message_without_tender_logs_private_purchase_audit() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    private_purchase_id = uuid4()
    message_id = None
    try:
        async with factory() as session:
            service = EmailAccountService(
                session,
                config,
                oauth=FakeOAuth(),  # type: ignore[arg-type]
                mail=FakeMail("PRIVATE-RFQ"),  # type: ignore[arg-type]
            )
            view = await service.record_outbound_message(
                from_email="rfq@oneeuro.net",
                from_name="OneEuro",
                to_emails=(f"private-{suffix}@example.de",),
                subject=f"Private RFQ {suffix}",
                body_text="Bitte Angebot senden.",
                tender_id=None,
                private_purchase_id=private_purchase_id,
                actor="tester",
                channel="smtp",
            )
            message_id = view.id
            assert view.account_id is None
            assert view.matched_tender_id is None
            assert view.direction == "outbound"
            audit = (
                (
                    await session.execute(
                        select(AuditLog)
                        .where(AuditLog.entity_id == str(private_purchase_id))
                        .order_by(AuditLog.id.desc())
                    )
                )
                .scalars()
                .first()
            )
            assert audit is not None
            assert audit.entity_type == "private_opportunity"
            assert audit.event_type is AuditEventType.EMAIL_SENT
    finally:
        async with factory() as session:
            if message_id is not None:
                await session.execute(delete(EmailMessageORM).where(EmailMessageORM.id == message_id))
                await session.commit()
        await dispose_engine()
