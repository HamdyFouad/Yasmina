"""Attachment download, scan and text-extraction diagnostics for synced e-mail."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from src.config import Settings
from src.integrations.clamav_client import ClamAVError, ClamAVResult
from src.models.enums import EmailAccountStatus, EmailQuoteParseStatus
from src.services.email_accounts import (
    EmailAccountService,
    EmailAttachmentBlocked,
    EmailAttachmentUnavailable,
    EmailNotFoundError,
)
from src.services.email_oauth import (
    ZohoAttachment,
    ZohoMailError,
    ZohoMessageContent,
    ZohoMessageSummary,
)
from src.services.email_quote_parser import parse_supplier_quote


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="email-attachments-jwt-secret-32-bytes",
        api_admin_password="test-admin-password",
        app_secret_key="email-attachments-secret",
        email_token_encryption_key="email-attachments-token-secret",
        email_sync_attachment_max_bytes=2 * 1024 * 1024,
        email_sync_attachment_text_limit=100_000,
    )


def quote_pdf(*, text: str = "Toilettenpapier") -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    table = Table(
        [
            ["Pos.", "Artikel", "Menge", "Preis je VE", "Lieferzeit"],
            ["1", text, "10", "25,60", "5-7 Werktage"],
            ["2", "Kosmetiktücher", "6", "21,00", "5-7 Werktage"],
        ],
        colWidths=[30, 180, 50, 70, 80],
    )
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    document.build([Paragraph("Angebotsnummer Q-2026-001", styles["Normal"]), table])
    return buffer.getvalue()


def _title_only_pdf() -> bytes:
    """A PDF page without a text layer (simulates a scanned attachment)."""

    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    document = canvas.Canvas(buffer, pagesize=A4)
    document.rect(72, 700, 200, 50, stroke=1, fill=0)
    document.showPage()
    document.save()
    return buffer.getvalue()


class FakeMail:
    def __init__(
        self,
        attachments: list[ZohoAttachment],
        payloads: dict[str, bytes | Exception],
        *,
        info_error: Exception | None = None,
    ) -> None:
        self.attachments = attachments
        self.payloads = payloads
        self.info_error = info_error
        self.downloaded: list[str] = []

    async def attachment_info(self, *args: object, **kwargs: object) -> list[ZohoAttachment]:
        if self.info_error is not None:
            raise self.info_error
        return self.attachments

    async def download_attachment(  # type: ignore[no-untyped-def]
        self,
        token: str,
        account_id: str,
        folder_id: str,
        message_id: str,
        attachment_id: str,
    ) -> bytes:
        self.downloaded.append(attachment_id)
        value = self.payloads[attachment_id]
        if isinstance(value, BaseException):
            raise value
        return value


class FakeScanner:
    def __init__(
        self,
        *,
        clean: bool = True,
        error: ClamAVError | None = None,
        signature: str | None = None,
    ) -> None:
        self.clean = clean
        self.error = error
        self.signature = signature
        self.calls = 0

    async def scan_bytes(self, data: bytes) -> ClamAVResult:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return ClamAVResult(
            clean=self.clean,
            signature=self.signature
            if self.signature is not None
            else (None if self.clean else "Eicar-Test"),
            raw="OK" if self.clean else "FOUND",
        )


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def make_account() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        email_address="sales@oneeuro.net",
        provider_account_id="acc-1",
        encrypted_access_token="token",
        token_expires_at=datetime.now(UTC) + timedelta(hours=1),
        status=EmailAccountStatus.ACTIVE,
    )


def make_service(
    mail: FakeMail,
    *,
    scanner: FakeScanner | None = None,
    audit: FakeAudit | None = None,
) -> EmailAccountService:
    service = EmailAccountService(
        SimpleNamespace(),  # type: ignore[arg-type]
        make_settings(),
        oauth=SimpleNamespace(),  # type: ignore[arg-type]
        mail=mail,  # type: ignore[arg-type]
        audit=audit or FakeAudit(),  # type: ignore[arg-type]
        scanner=scanner,  # type: ignore[arg-type]
    )

    async def access_token(account: Any, *, actor: str, force: bool = False) -> str:
        del account, actor, force
        return "access-token"

    service.access_token = access_token  # type: ignore[method-assign]
    return service


def summary(*, has_attachments: bool = True) -> ZohoMessageSummary:
    return ZohoMessageSummary(
        message_id="m-1",
        thread_id="t-1",
        folder_id="inbox",
        from_email="supplier@example.de",
        from_name="Supplier",
        to_emails=("sales@oneeuro.net",),
        cc_emails=(),
        subject="RFQ TENDER-1",
        summary="Please see attached.",
        received_at=datetime.now(UTC),
        is_unread=True,
        has_attachments=has_attachments,
    )


async def test_clean_pdf_attachment_yields_text_for_the_quote_parser() -> None:
    mail = FakeMail(
        [ZohoAttachment(attachment_id="a-1", name="angebot.pdf", size=2048)],
        {"a-1": quote_pdf()},
    )
    service = make_service(mail, scanner=FakeScanner())

    metadata, texts, scanned = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id="inbox",
    )

    assert scanned == 1
    assert len(metadata) == 1
    entry = metadata[0]
    assert entry["text_status"] == "extracted"
    assert entry["scan_status"] == "clean"
    assert entry["text_chars"] > 0
    assert entry["text_preview"] is not None
    assert "Toilettenpapier" in entry["text_preview"]
    assert entry["content_type"] == "application/pdf"
    assert entry["page_count"] is not None
    assert texts and "Toilettenpapier" in texts[0].text

    parsed = parse_supplier_quote(
        subject="RFQ TENDER-1",
        body_text="Please see attached.",
        attachments=texts,
    )
    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    assert parsed.quote.line_items
    assert parsed.quote.quote_reference == "Q-2026-001"
    assert parsed.quote.source_evidence[0].startswith("PDF attachment: angebot.pdf")


async def test_pdf_without_text_layer_is_reported_as_no_text() -> None:
    mail = FakeMail(
        [ZohoAttachment(attachment_id="a-1", name="scan.pdf", size=1024)],
        {"a-1": _title_only_pdf()},
    )
    service = make_service(mail, scanner=FakeScanner())

    metadata, texts, _ = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id="inbox",
    )

    assert texts == ()
    entry = metadata[0]
    assert entry["text_status"] == "no_text"
    assert "no text layer" in entry["error"]
    assert entry["page_count"] == 1


async def test_scan_unavailable_still_extracts_text_but_viewer_fails_closed() -> None:
    mail = FakeMail(
        [ZohoAttachment(attachment_id="a-1", name="angebot.pdf", size=2048)],
        {"a-1": quote_pdf()},
    )
    scanner = FakeScanner(error=ClamAVError("clamd down"))
    service = make_service(mail, scanner=scanner)

    metadata, texts, _ = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id="inbox",
    )

    assert metadata[0]["scan_status"] == "unavailable"
    assert metadata[0]["text_status"] == "extracted"
    assert texts

    row = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        provider_message_id="m-1",
        folder_id="inbox",
        attachments_json=list(metadata),
    )
    service.messages = SimpleNamespace(get=lambda _id: _async_value(row))  # type: ignore[assignment]
    service.accounts = SimpleNamespace(get=lambda _id: _async_value(make_account()))  # type: ignore[assignment]

    with pytest.raises(EmailAttachmentUnavailable):
        await service.attachment_bytes(row.id, "a-1", actor="tester")


async def test_infected_attachment_is_quarantined_and_never_parsed() -> None:
    mail = FakeMail(
        [ZohoAttachment(attachment_id="a-1", name="angebot.pdf", size=2048)],
        {"a-1": quote_pdf()},
    )
    service = make_service(mail, scanner=FakeScanner(clean=False))

    metadata, texts, _ = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id="inbox",
    )

    assert texts == ()
    entry = metadata[0]
    assert entry["scan_status"] == "infected"
    assert entry["text_status"] == "quarantined"
    row = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        provider_message_id="m-1",
        folder_id="inbox",
        attachments_json=list(metadata),
    )
    service.messages = SimpleNamespace(get=lambda _id: _async_value(row))  # type: ignore[assignment]
    service.accounts = SimpleNamespace(get=lambda _id: _async_value(make_account()))  # type: ignore[assignment]
    with pytest.raises(EmailAttachmentBlocked):
        await service.attachment_bytes(row.id, "a-1", actor="tester")


async def test_unsupported_and_oversized_attachments_are_listed_with_reasons() -> None:
    mail = FakeMail(
        [
            ZohoAttachment(attachment_id="zip", name="paket.zip", size=512),
            ZohoAttachment(attachment_id="big", name="riesig.pdf", size=50 * 1024 * 1024),
            ZohoAttachment(attachment_id="pdf", name="angebot.pdf", size=2048),
        ],
        {"zip": b"PK\x03\x04", "pdf": quote_pdf()},
    )
    service = make_service(mail, scanner=FakeScanner())

    metadata, texts, scanned = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id="inbox",
    )

    by_id = {entry["attachment_id"]: entry for entry in metadata}
    assert by_id["zip"]["text_status"] == "unsupported"
    assert by_id["big"]["text_status"] == "too_large"
    assert by_id["pdf"]["text_status"] == "extracted"
    assert scanned == 2  # zip + pdf, the oversized file is never downloaded
    assert len(texts) == 1


async def test_content_attachments_are_used_when_info_endpoint_fails() -> None:
    mail = FakeMail(
        [],
        {"a-1": quote_pdf()},
        info_error=ZohoMailError("attachmentinfo unavailable", status_code=500),
    )
    content = ZohoMessageContent(
        message_id="m-1",
        html=None,
        text="Please see attached.",
        attachments=(ZohoAttachment(attachment_id="a-1", name="angebot.pdf", size=2048),),
    )
    service = make_service(mail, scanner=FakeScanner())

    metadata, texts, _ = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id="inbox",
        content=content,
    )

    assert metadata[0]["filename"] == "angebot.pdf"
    assert metadata[0]["text_status"] == "extracted"
    assert texts


async def test_attachment_without_folder_is_skipped() -> None:
    mail = FakeMail([ZohoAttachment(attachment_id="a-1", name="angebot.pdf")], {})
    service = make_service(mail, scanner=FakeScanner())

    metadata, texts, scanned = await service._attachment_details(  # noqa: SLF001
        make_account(),
        actor="tester",
        summary=summary(),
        folder_id=None,
    )

    assert (metadata, texts, scanned) == ((), (), 0)
    assert mail.downloaded == []


async def test_attachment_bytes_returns_scanned_bytes_and_audits() -> None:
    mail = FakeMail(
        [ZohoAttachment(attachment_id="a-1", name="angebot.pdf", size=2048)],
        {"a-1": quote_pdf()},
    )
    audit = FakeAudit()
    service = make_service(mail, scanner=FakeScanner(), audit=audit)
    row = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        provider_message_id="m-1",
        folder_id="inbox",
        attachments_json=[
            {
                "attachment_id": "a-1",
                "filename": "angebot.pdf",
                "content_type": "application/pdf",
                "size": 2048,
                "text_status": "extracted",
            }
        ],
    )
    service.messages = SimpleNamespace(get=lambda _id: _async_value(row))  # type: ignore[assignment]
    service.accounts = SimpleNamespace(get=lambda _id: _async_value(make_account()))  # type: ignore[assignment]

    attachment = await service.attachment_bytes(row.id, "a-1", actor="tester")

    assert attachment.filename == "angebot.pdf"
    assert attachment.content_type == "application/pdf"
    assert attachment.data.startswith(b"%PDF")
    assert audit.entries[-1]["event_type"].value == "EMAIL_ATTACHMENT_VIEWED"
    assert audit.entries[-1]["payload"]["action"] == "view"


async def test_attachment_bytes_rejects_unknown_attachment() -> None:
    service = make_service(FakeMail([], {}), scanner=FakeScanner())
    row = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        provider_message_id="m-1",
        folder_id="inbox",
        attachments_json=[],
    )
    service.messages = SimpleNamespace(get=lambda _id: _async_value(row))  # type: ignore[assignment]
    service.accounts = SimpleNamespace(get=lambda _id: _async_value(make_account()))  # type: ignore[assignment]

    with pytest.raises(EmailNotFoundError):
        await service.attachment_bytes(row.id, "missing", actor="tester")


async def _async_value(value: Any) -> Any:
    return value
