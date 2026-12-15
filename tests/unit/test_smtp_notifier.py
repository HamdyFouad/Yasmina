"""SMTP password-reset delivery tests with an injected sender."""

from __future__ import annotations

from uuid import uuid4

import aiosmtplib
import pytest

import src.api.routes.auth as auth_routes
from src.config import Settings
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.repositories.user_repository import UserView


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": None,
        "smtp_host": "smtp.example.test",
        "smtp_port": 587,
        "smtp_from_email": "noreply@example.test",
        "smtp_from_name": "Yasmina",
        "smtp_username": "mailer",
        "smtp_password": "secret",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


class FakeSender:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[object, dict[str, object]]] = []

    async def __call__(self, message: object, **kwargs: object) -> None:
        self.calls.append((message, kwargs))
        if self.error is not None:
            raise self.error


async def test_smtp_delivers_reset_token() -> None:
    sender = FakeSender()
    notifier = SmtpNotifier(make_settings(), sender=sender)

    assert await notifier.send_password_reset(
        "user@example.test",
        username="operator",
        token="reset-token-123",
        expires_minutes=15,
    )

    message, kwargs = sender.calls[0]
    assert message["To"] == "user@example.test"  # type: ignore[index]
    assert message["Subject"] == "Yasmina password reset"  # type: ignore[index]
    assert "reset-token-123" in message.get_content()  # type: ignore[attr-defined]
    assert kwargs["hostname"] == "smtp.example.test"
    assert kwargs["port"] == 587
    assert kwargs["start_tls"] is True
    assert kwargs["use_tls"] is False
    assert kwargs["password"] == "secret"


async def test_smtp_failure_is_reported_without_raising() -> None:
    notifier = SmtpNotifier(
        make_settings(),
        sender=FakeSender(error=aiosmtplib.SMTPException("relay unavailable")),
    )

    assert (
        await notifier.send_password_reset(
            "user@example.test",
            username="operator",
            token="reset-token-123",
            expires_minutes=15,
        )
        is False
    )


async def test_unconfigured_smtp_raises_configuration_error() -> None:
    notifier = SmtpNotifier(make_settings(smtp_host=None))

    assert notifier.configured is False
    with pytest.raises(SmtpError, match="not configured"):
        await notifier.send_password_reset(
            "user@example.test",
            username="operator",
            token="reset-token-123",
            expires_minutes=15,
        )


def test_smtp_transport_modes_are_mutually_exclusive() -> None:
    with pytest.raises(ValueError, match="mutually exclusive"):
        make_settings(smtp_starttls=True, smtp_ssl=True)


async def test_password_reset_delivery_prefers_smtp(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    delivered: list[dict[str, object]] = []

    class FakeSmtp:
        configured = True

        def __init__(self, settings: Settings) -> None:
            self.settings = settings

        async def send_password_reset(self, recipient: str, **kwargs: object) -> bool:
            delivered.append({"recipient": recipient, **kwargs})
            return True

    class FakeTelegram:
        configured = False

        def __init__(self, settings: Settings) -> None:
            self.settings = settings

    monkeypatch.setattr(auth_routes, "SmtpNotifier", FakeSmtp)
    monkeypatch.setattr(auth_routes, "TelegramNotifier", FakeTelegram)
    user = UserView(
        id=uuid4(),
        username="operator",
        email="operator@example.test",
        roles=(),
        is_active=True,
    )

    assert await auth_routes._deliver_reset_token(make_settings(), user, "reset-token") is True
    assert delivered == [
        {
            "recipient": "operator@example.test",
            "username": "operator",
            "token": "reset-token",
            "expires_minutes": 15,
        }
    ]


async def test_smtp_offer_delivery_failure_raises() -> None:
    notifier = SmtpNotifier(
        make_settings(),
        sender=FakeSender(error=OSError("relay refused offer")),
    )

    with pytest.raises(SmtpError, match="relay refused offer"):
        await notifier.send_offer(
            "buyer@example.test",
            offer_number="AN-2026-0001",
            customer_name="Stadt Muster",
            pdf=b"%PDF-1.7 offer",
        )


async def test_smtp_offer_delivery_succeeds_with_pdf_and_x84() -> None:
    sender = FakeSender()
    notifier = SmtpNotifier(make_settings(), sender=sender)

    assert await notifier.send_offer(
        "buyer@example.test",
        offer_number="AN-2026-0001",
        customer_name="Stadt Muster",
        pdf=b"%PDF-1.7 offer",
        x84=b"<GAEB/>",
        x84_filename="AN-2026-0001.x84",
    )
    message, _ = sender.calls[0]
    attachments = list(message.iter_attachments())  # type: ignore[attr-defined]
    assert [part.get_filename() for part in attachments] == [
        "Angebot-AN-2026-0001.pdf",
        "AN-2026-0001.x84",
    ]


async def test_smtp_invoice_delivery_attaches_pdf_and_xml() -> None:
    sender = FakeSender()
    notifier = SmtpNotifier(make_settings(), sender=sender)

    assert await notifier.send_invoice(
        "buyer@example.test",
        invoice_number="INV-2026-0001",
        pdf=b"%PDF-1.7 invoice",
        xml=b"<Invoice/>",
        buyer_name="Stadt Muster",
    )

    message, kwargs = sender.calls[0]
    assert message["To"] == "buyer@example.test"  # type: ignore[index]
    assert message["Subject"] == "Yasmina invoice INV-2026-0001"  # type: ignore[index]
    attachments = list(message.iter_attachments())  # type: ignore[attr-defined]
    assert [part.get_filename() for part in attachments] == [
        "INV-2026-0001.pdf",
        "INV-2026-0001.xml",
    ]
    assert kwargs["start_tls"] is True


async def test_smtp_invoice_delivery_applies_subject_body_and_cc() -> None:
    sender = FakeSender()
    notifier = SmtpNotifier(make_settings(), sender=sender)

    assert await notifier.send_invoice(
        "buyer@example.test",
        invoice_number="INV-2026-0001",
        pdf=b"%PDF-1.7 invoice",
        xml=b"<Invoice/>",
        buyer_name="Stadt Muster",
        subject="Ihre Rechnung",
        message_text="Bitte prüfen Sie die Rechnung.",
        cc_emails=("controller@example.test", " accounting@example.test "),
    )

    message, _ = sender.calls[0]
    assert message["Subject"] == "Ihre Rechnung"  # type: ignore[index]
    assert message["Cc"] == "controller@example.test, accounting@example.test"  # type: ignore[index]
    content = next(
        part.get_content()
        for part in message.walk()  # type: ignore[attr-defined]
        if part.get_content_type() == "text/plain"
    )
    assert "Bitte prüfen Sie die Rechnung." in content
    assert "ZUGFeRD PDF" in content
