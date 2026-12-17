"""Billing API route tests with injected repositories (no live database)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from src.api.deps import (
    get_audit_service,
    get_credit_note_repository,
    get_email_account_service,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_session,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="billing-api-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


class FakeSession:
    async def get(self, model: Any, key: Any) -> None:
        return None


class FakeInvoiceRepository:
    def __init__(self) -> None:
        self.invoice_id = uuid4()
        self.offer_id = uuid4()
        self.payments: list[tuple[UUID, Any, str | None]] = []
        self.overdue_batch_marked = False
        self.record = SimpleNamespace(
            offer_id=self.offer_id,
            artifacts={},
            invoice=SimpleNamespace(
                invoice_number="INV-2026-0001",
                buyer=SimpleNamespace(email="buyer@example.test", name="Stadt Muster"),
            ),
            as_dict=lambda: {
                "id": str(self.invoice_id),
                "invoice_number": "INV-2026-0001",
                "status": "ISSUED",
                "total_gross": "119.00",
                "buyer_email": "buyer@example.test",
            },
        )

    async def list(self, **kwargs: Any) -> list[Any]:
        return [self.record]

    async def count(self, **kwargs: Any) -> int:
        return 1

    async def get_by_id(self, invoice_id: UUID) -> Any:
        return self.record if invoice_id == self.invoice_id else None

    async def events(self, invoice_id: UUID) -> list[dict[str, Any]]:
        return [{"event_type": "ISSUED", "sequence": 1}]

    async def verify_event_chain(self, invoice_id: UUID) -> bool:
        return True

    async def record_payment(
        self,
        invoice_id: UUID,
        amount: Any,
        *,
        actor: str | None = None,
        reference: str | None = None,
    ) -> Any:
        self.payments.append((invoice_id, amount, reference))
        self.record.as_dict = lambda: {
            "id": str(invoice_id),
            "invoice_number": "INV-2026-0001",
            "status": "PARTIALLY_PAID",
            "total_gross": "119.00",
        }
        return self.record

    async def cancel(
        self,
        invoice_id: UUID,
        *,
        actor: str | None = None,
        reason: str,
    ) -> Any:
        self.record.as_dict = lambda: {
            "id": str(invoice_id),
            "invoice_number": "INV-2026-0001",
            "status": "CANCELLED",
            "total_gross": "119.00",
        }
        return self.record

    async def record_email_sent(
        self,
        invoice_id: UUID,
        *,
        actor: str | None,
        recipient: str,
        artifacts: list[str],
    ) -> Any:
        return self.record

    async def mark_overdue_batch(self, *, today: Any = None) -> list[Any]:
        self.overdue_batch_marked = True
        return []

    async def list_dunning_candidates(self, **kwargs: Any) -> list[Any]:
        return []

    async def record_dunning(self, invoice_id: UUID, **kwargs: Any) -> bool:
        return True


class FakeQuotationSyncRepository:
    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []

    async def enqueue_document(
        self,
        doctype: str,
        reference_type: str,
        reference_id: UUID,
        *,
        reference: str,
        offer_id: UUID | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 6,
        commit: bool = True,
    ) -> tuple[SimpleNamespace, bool]:
        self.documents.append(
            {
                "doctype": doctype,
                "reference_type": reference_type,
                "reference_id": reference_id,
                "reference": reference,
                "offer_id": offer_id,
                "payload": payload,
            }
        )
        return (
            SimpleNamespace(
                id=uuid4(),
                doctype=doctype,
                reference_type=reference_type,
                reference_id=reference_id,
                offer_number=reference,
                offer_id=offer_id,
                payload=payload or {},
            ),
            True,
        )


class FakeCreditNoteRepository:
    def __init__(self) -> None:
        self.note_id = uuid4()

    async def issue(self, invoice_id: UUID, **kwargs: Any) -> Any:
        return SimpleNamespace(
            id=self.note_id,
            as_dict=lambda: {
                "id": str(self.note_id),
                "credit_note_number": "GS-2026-0001",
                "invoice_id": str(invoice_id),
                "total_gross": "26.00",
            },
        )

    async def attach_artifacts(self, credit_note_id: UUID, artifacts: dict[str, Any]) -> Any:
        assert credit_note_id == self.note_id
        return SimpleNamespace(
            id=self.note_id,
            as_dict=lambda: {
                "id": str(self.note_id),
                "credit_note_number": "GS-2026-0001",
                "total_gross": "26.00",
                "artifacts": artifacts,
            },
        )


class FakeOfferRepository:
    def __init__(self, *, owner: str = "sales-a") -> None:
        self.owner = owner

    async def get(self, offer_id: UUID) -> Any:
        return SimpleNamespace(offer=SimpleNamespace(owner=self.owner, offer_number="ANG-2026-0001"))


class FakeStorage:
    def __init__(self, *, present: bool = True) -> None:
        self.present = present
        self.requested: list[str] = []

    async def exists(self, object_name: str) -> bool:
        return self.present

    async def get_bytes(self, object_name: str) -> bytes:
        self.requested.append(object_name)
        return b"%PDF-1.7 invoice"


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class FakeEmailAccountService:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.account_id = uuid4()
        self.messages: list[dict[str, Any]] = []

    async def default_account(self) -> Any:
        return SimpleNamespace(id=self.account_id)

    async def send_message(self, account_id: UUID, **kwargs: Any) -> Any:
        self.messages.append({"account_id": account_id, **kwargs})
        return SimpleNamespace(id=uuid4())


def make_client(
    *,
    offer_owner: str = "sales-a",
    storage_present: bool = True,
    subject: str = "admin-user",
    roles: list[Role] | None = None,
    email_service: Any | None = None,
) -> tuple[TestClient, FakeInvoiceRepository, FakeCreditNoteRepository, str]:
    settings = make_settings()
    invoices = FakeInvoiceRepository()
    credits = FakeCreditNoteRepository()
    audit = FakeAudit()
    email_accounts = email_service or FakeEmailAccountService(configured=False)
    app = create_app(settings, run_startup_checks=False)
    app.dependency_overrides[get_session] = lambda: FakeSession()
    app.dependency_overrides[get_invoice_repository] = lambda: invoices
    app.dependency_overrides[get_credit_note_repository] = lambda: credits
    app.dependency_overrides[get_offer_repository] = lambda: FakeOfferRepository(owner=offer_owner)
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage(present=storage_present)
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_quotation_sync_repository] = FakeQuotationSyncRepository
    app.dependency_overrides[get_email_account_service] = lambda: email_accounts
    app.state.test_audit = audit
    token = create_access_token(settings, subject, roles or [Role.ADMIN])
    return TestClient(app), invoices, credits, token


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_invoice_list_and_payment_endpoints(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def fake_credit_documents(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "zugferd": {"object_name": "credit-notes/GS-2026-0001.pdf"},
            "xrechnung": {"object_name": "credit-notes/GS-2026-0001.xml"},
        }

    monkeypatch.setattr(
        "src.api.routes.invoices.generate_credit_note_documents",
        fake_credit_documents,
    )
    client, invoices, _, token = make_client()
    with client:
        listed = client.get("/api/v1/invoices", headers=auth(token))
        assert listed.status_code == 200, listed.text
        assert listed.json()["count"] == 1

        paid = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/payments",
            json={"amount": "50.00", "reference": "BANK-1"},
            headers=auth(token),
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["invoice"]["status"] == "PARTIALLY_PAID"
        assert invoices.payments[0][1] == 50

        credit = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/credits",
            json={"amount": "26.00", "reason": "Retoure"},
            headers=auth(token),
        )
        assert credit.status_code == 200, credit.text
        assert credit.json()["credit_note"]["credit_note_number"] == "GS-2026-0001"
        audit_types = [entry["event_type"].value for entry in client.app.state.test_audit.events]
        assert "INVOICE_PAYMENT_RECORDED" in audit_types
        assert "INVOICE_CREDITED" in audit_types


def test_invoice_detail_and_events() -> None:
    client, invoices, _, token = make_client()
    with client:
        response = client.get(f"/api/v1/invoices/{invoices.invoice_id}", headers=auth(token))
        assert response.status_code == 200, response.text
        assert response.json()["event_chain_valid"] is True
        assert response.json()["events"][0]["event_type"] == "ISSUED"


def test_invoice_document_downloads_resolve_the_offer_number() -> None:
    client, invoices, _, token = make_client()
    with client:
        pdf = client.get(
            f"/api/v1/invoices/{invoices.invoice_id}/documents/zugferd",
            headers=auth(token),
        )
        assert pdf.status_code == 200, pdf.text
        assert pdf.headers["content-type"] == "application/pdf"
        assert 'filename="INV-2026-0001.pdf"' in pdf.headers["content-disposition"]
        assert pdf.content.startswith(b"%PDF")

        xml = client.get(
            f"/api/v1/invoices/{invoices.invoice_id}/documents/xrechnung",
            headers=auth(token),
        )
        assert xml.status_code == 200, xml.text
        assert xml.headers["content-type"] == "application/xml"
        assert 'filename="INV-2026-0001.xml"' in xml.headers["content-disposition"]

        unknown_format = client.get(
            f"/api/v1/invoices/{invoices.invoice_id}/documents/paper",
            headers=auth(token),
        )
        assert unknown_format.status_code == 404
        assert "zugferd" in unknown_format.json()["detail"]

        unknown_invoice = client.get(
            f"/api/v1/invoices/{uuid4()}/documents/zugferd",
            headers=auth(token),
        )
        assert unknown_invoice.status_code == 404


def test_invoice_documents_report_ungenerated_files() -> None:
    client, invoices, _, token = make_client(storage_present=False)
    with client:
        response = client.get(
            f"/api/v1/invoices/{invoices.invoice_id}/documents/zugferd",
            headers=auth(token),
        )
        assert response.status_code == 404
        assert "generated" in response.json()["detail"]


def test_sales_users_only_download_their_own_invoice_documents() -> None:
    client, invoices, _, token = make_client(
        offer_owner="sales-a",
        subject="sales-a",
        roles=[Role.SALES],
    )
    with client:
        allowed = client.get(
            f"/api/v1/invoices/{invoices.invoice_id}/documents/xrechnung",
            headers=auth(token),
        )
        assert allowed.status_code == 200, allowed.text

    other, other_invoices, _, other_token = make_client(
        offer_owner="sales-b",
        subject="sales-a",
        roles=[Role.SALES],
    )
    with other:
        forbidden = other.get(
            f"/api/v1/invoices/{other_invoices.invoice_id}/documents/xrechnung",
            headers=auth(other_token),
        )
        assert forbidden.status_code == 403


def test_invoice_cancel_endpoint_requires_a_reason() -> None:
    client, invoices, _, token = make_client()
    with client:
        missing = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/cancel",
            json={"reason": "no"},
            headers=auth(token),
        )
        assert missing.status_code == 422

        cancelled = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/cancel",
            json={"reason": "Duplicate delivery"},
            headers=auth(token),
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["invoice"]["status"] == "CANCELLED"
        assert [entry["event_type"].value for entry in client.app.state.test_audit.events] == [
            "INVOICE_CANCELLED"
        ]


def test_invoice_email_endpoint_delivers_buyer_documents(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sent: list[dict[str, Any]] = []

    class FakeSmtp:
        configured = True

        def __init__(self, settings: Any) -> None:
            self.settings = settings

        async def send_invoice(self, recipient: str, **kwargs: Any) -> bool:
            sent.append({"recipient": recipient, **kwargs})
            return True

    monkeypatch.setattr("src.api.routes.invoices.SmtpNotifier", FakeSmtp)
    client, invoices, _, token = make_client()
    with client:
        response = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/email",
            json={},
            headers=auth(token),
        )
        assert response.status_code == 200, response.text
        assert response.json()["delivery"]["recipient"] == "buyer@example.test"
        assert sent[0]["invoice_number"] == "INV-2026-0001"
        assert sent[0]["pdf"].startswith(b"%PDF")
        assert [entry["event_type"].value for entry in client.app.state.test_audit.events][
            -1
        ] == "INVOICE_EMAILED"

        missing = client.post(
            f"/api/v1/invoices/{uuid4()}/email",
            json={},
            headers=auth(token),
        )
        assert missing.status_code == 404


def test_invoice_email_supports_channel_subject_body_and_cc(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sent: list[dict[str, Any]] = []

    class FakeSmtp:
        configured = True

        def __init__(self, settings: Any) -> None:
            self.settings = settings

        async def send_invoice(self, recipient: str, **kwargs: Any) -> bool:
            sent.append({"recipient": recipient, **kwargs})
            return True

    monkeypatch.setattr("src.api.routes.invoices.SmtpNotifier", FakeSmtp)
    client, invoices, _, token = make_client()
    with client:
        response = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/email",
            json={
                "channel": "smtp",
                "cc_emails": ["cc1@example.com", "cc2@example.com"],
                "subject": "Ihre Rechnung INV-2026-0001",
                "message": "Bitte beachten Sie die neue Bankverbindung.",
            },
            headers=auth(token),
        )
        assert response.status_code == 200, response.text
        delivery = response.json()["delivery"]
        assert delivery["channel"] == "smtp"
        assert delivery["cc_emails"] == ["cc1@example.com", "cc2@example.com"]
        assert delivery["subject"] == "Ihre Rechnung INV-2026-0001"
        assert sent[0]["subject"] == "Ihre Rechnung INV-2026-0001"
        assert sent[0]["message_text"] == "Bitte beachten Sie die neue Bankverbindung."
        assert sent[0]["cc_emails"] == ("cc1@example.com", "cc2@example.com")

        alias = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/email",
            json={"channel": "smtp", "body": "Body alias text", "subject": "Alias"},
            headers=auth(token),
        )
        assert alias.status_code == 200, alias.text
        assert sent[1]["message_text"] == "Body alias text"


def test_invoice_email_explicit_zoho_channel_uses_cc_and_subject() -> None:
    email_service = FakeEmailAccountService(configured=True)
    client, invoices, _, token = make_client(email_service=email_service)
    with client:
        response = client.post(
            f"/api/v1/invoices/{invoices.invoice_id}/email",
            json={
                "channel": "zoho",
                "cc_emails": ["controller@example.com"],
                "subject": "Rechnung per Zoho",
                "message": "Anbei die Rechnung.",
            },
            headers=auth(token),
        )
        assert response.status_code == 200, response.text
        assert response.json()["delivery"]["channel"] == "zoho"
        assert email_service.messages[0]["subject"] == "Rechnung per Zoho"
        assert email_service.messages[0]["body_text"] == "Anbei die Rechnung."
        assert email_service.messages[0]["cc_emails"] == ("controller@example.com",)

    unavailable_client, unavailable_invoices, _, unavailable_token = make_client(
        email_service=FakeEmailAccountService(configured=False)
    )
    with unavailable_client:
        unavailable = unavailable_client.post(
            f"/api/v1/invoices/{unavailable_invoices.invoice_id}/email",
            json={"channel": "zoho"},
            headers=auth(unavailable_token),
        )
        assert unavailable.status_code == 503
        assert "Zoho Mail is unavailable" in unavailable.text


def test_manual_dunning_check_supports_dry_run_and_admin_rbac() -> None:
    client, repo, _, token = make_client()
    with client:
        dry_run = client.post(
            "/api/v1/invoices/dunning/run",
            json={"dry_run": True},
            headers=auth(token),
        )
    assert dry_run.status_code == 200, dry_run.text
    assert dry_run.json()["dry_run"] is True
    assert dry_run.json()["candidates"] == 0
    assert repo.overdue_batch_marked is False

    sales_client, _, _, sales_token = make_client(
        subject="sales-a",
        roles=[Role.SALES],
    )
    with sales_client:
        forbidden = sales_client.post(
            "/api/v1/invoices/dunning/run",
            json={"dry_run": True},
            headers=auth(sales_token),
        )
    assert forbidden.status_code == 403
