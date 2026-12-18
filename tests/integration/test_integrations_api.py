"""API integration tests for ERPNext approval and n8n routes (mocked I/O)."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from src.api.deps import (
    get_audit_service,
    get_email_account_service,
    get_erpnext_client,
    get_integration_repository,
    get_n8n_client,
    get_object_storage,
    get_offer_repository,
    get_private_purchases_service,
    get_quotation_sync_repository,
    get_session,
    get_smtp_notifier,
    get_supplier_quote_repository,
    get_tender_repository,
    get_workflow_checkpointer,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.integrations.erpnext_client import ERPQuotation
from src.integrations.n8n_client import (
    N8nDispatchResult,
    sign_body,
    verify_callback_signature,
)
from src.integrations.smtp_notifier import SmtpError
from src.main import create_app
from src.models.enums import (
    AuditEventType,
    CustomerOfferStatus,
    ProcurementProcedure,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.schemas import (
    CustomerOffer,
    CustomerOfferLine,
    SupplierQuote,
    SupplierQuoteLine,
    Tender,
    TenderItem,
    q2,
    q4,
)
from src.repositories.integration_repository import IdempotencyRecord
from src.repositories.offer_repository import StoredOffer
from src.repositories.supplier_quote_repository import StoredSupplierQuote
from src.repositories.tender_repository import StoredTender
from src.services.approval_service import generate_keypair, sign_offer
from src.services.email_accounts import EmailAccountServiceError

PRIVATE_KEY, PUBLIC_KEY = generate_keypair()
JWT_SECRET = "test-jwt-secret-key-with-at-least-32-bytes"
N8N_SECRET = "test-n8n-callback-secret"
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        jwt_secret_key=JWT_SECRET,
        api_admin_password="test-admin-password",
        ed25519_approval_public_key=PUBLIC_KEY,
        ed25519_approval_private_key=PRIVATE_KEY,
        n8n_webhook_hmac_secret=N8N_SECRET,
        n8n_callback_url="https://api.example.test/api/v1/integrations/n8n/supplier-quotes",
        n8n_callback_max_age_seconds=300,
    )


SETTINGS = make_settings()
SALES_TOKEN = create_access_token(SETTINGS, "sales-user", [Role.SALES])
APPROVER_TOKEN = create_access_token(SETTINGS, "approver-user", [Role.APPROVER])


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def make_tender() -> Tender:
    return Tender(
        tender_number="T-1",
        title="Rahmenvertrag Hygiene",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.GAEB_X83,
        submission_deadline=datetime(2026, 2, 1, tzinfo=UTC),
        items=[
            TenderItem(
                position_number="1.1",
                short_text="Nitrilhandschuhe blau Gr. M",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
            )
        ],
    )


def make_offer() -> CustomerOffer:
    cost = Decimal("10.0000")
    margin = Decimal("0.15")
    unit_price = q4(cost * (Decimal(1) + margin))
    line = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=cost,
        margin_rate=margin,
        unit_price_net=unit_price,
        total_net=q2(Decimal("10.0000") * unit_price),
    )
    net = line.total_net
    vat = q2(net * Decimal("0.19"))
    return CustomerOffer(
        offer_number="AN-2026-0001",
        customer_name="Stadt Muster",
        customer_contact_email="einkauf@example.com",
        status=CustomerOfferStatus.DRAFT,
        lines=[line],
        margin_rate=margin,
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2026, 12, 31),
    )


def make_quote() -> SupplierQuote:
    return SupplierQuote(
        supplier_name="Hygiene Gross GmbH",
        supplier_contact_email="sales@example.com",
        quote_reference="ANG-77",
        lines=[
            SupplierQuoteLine(
                line_number=1,
                description="Nitrilhandschuhe blau Gr. M",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
                unit_price_net=Decimal("10.0000"),
            )
        ],
    )


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def flush(self) -> None:
        return None

    async def get(self, model: Any, key: Any) -> None:
        return None


class FakeTenderRepository:
    def __init__(self, tender: Tender) -> None:
        self.tender = tender

    async def get(self, tender_id: UUID) -> StoredTender | None:
        if tender_id == self.tender.id:
            return StoredTender(tender=self.tender)
        return None


class FakePrivateService:
    async def rfq_tender(self, opportunity_id: UUID, *, actor: str) -> Tender:
        del opportunity_id, actor
        return make_tender()


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)

    async def record_clamav(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


class FakeIntegrationRepository:
    def __init__(self) -> None:
        self.records: dict[str, IdempotencyRecord] = {}

    async def reserve(
        self,
        *,
        key: str,
        operation: str,
        request_hash: str,
        stale_after_seconds: int | None = None,
    ) -> tuple[IdempotencyRecord, bool]:
        if key in self.records:
            return self.records[key], False
        record = IdempotencyRecord(key, operation, request_hash, "pending", None)
        self.records[key] = record
        return record, True

    async def mark_succeeded(self, key: str, response: dict[str, Any]) -> None:
        self.records[key] = replace(self.records[key], status="succeeded", response=response)

    async def mark_failed(
        self,
        key: str,
        error: str,
        *,
        response: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {"error": error}
        if response:
            payload.update(response)
        self.records[key] = replace(self.records[key], status="failed", response=payload)

    async def reopen(
        self,
        key: str,
        *,
        response: dict[str, Any] | None = None,
    ) -> None:
        self.records[key] = replace(self.records[key], status="pending", response=response)


class FakeQuoteRepository:
    def __init__(self) -> None:
        self.saved: list[SupplierQuote] = []

    async def save(self, quote: SupplierQuote) -> StoredSupplierQuote:
        self.saved.append(quote)
        return StoredSupplierQuote(quote_id=quote.id, created=True)


class FakeN8n:
    configured = True
    callback_url = "https://api.example.test/api/v1/integrations/n8n/supplier-quotes"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.calls: list[dict[str, Any]] = []

    async def dispatch_rfq(
        self,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
    ) -> N8nDispatchResult:
        self.calls.append({"payload": payload, "idempotency_key": idempotency_key})
        return N8nDispatchResult(202, idempotency_key, {"accepted": True})

    def verify_callback(self, body: bytes, headers: Any) -> int:
        signature = next(
            (value for key, value in headers.items() if key.lower() == "x-yasmina-signature"),
            "",
        )
        timestamp = next(
            (value for key, value in headers.items() if key.lower() == "x-yasmina-timestamp"),
            "",
        )
        return verify_callback_signature(
            N8N_SECRET,
            body,
            timestamp,
            signature,
            max_age_seconds=300,
        )


class FakeEmailAccounts:
    def __init__(self) -> None:
        self.account = SimpleNamespace(id=uuid4(), email_address="sales@oneeuro.net")
        self.calls: list[dict[str, Any]] = []
        self.outbound: list[dict[str, Any]] = []

    async def default_account(self) -> Any:
        return self.account

    async def send_message(self, account_id: UUID, **kwargs: Any) -> Any:
        self.calls.append({"account_id": account_id, **kwargs})
        return SimpleNamespace(provider_message_id=f"zoho-{len(self.calls)}")

    async def record_outbound_message(self, **kwargs: Any) -> Any:
        self.outbound.append(kwargs)
        return SimpleNamespace(
            provider_message_id=f"smtp-copy-{len(self.outbound)}",
            matched_tender_id=kwargs.get("tender_id"),
        )


class FakeSmtp:
    configured = True
    sender_email = "rfq@oneeuro.net"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def send_rfq(self, recipient: str, **kwargs: Any) -> None:
        self.calls.append({"recipient": recipient, **kwargs})
        if self.fail:
            raise SmtpError("SMTP delivery failed: connection refused")


class FakeERPNext:
    configured = True

    def __init__(self) -> None:
        self.offers: list[CustomerOffer] = []

    async def create_quotation(self, offer: CustomerOffer) -> ERPQuotation:
        self.offers.append(offer)
        return ERPQuotation(
            name="QTN-2026-0001",
            title=f"Yasmina {offer.offer_number} | {offer.customer_name}",
            created=True,
            payload={},
        )


class FakeOfferRepository:
    def __init__(self) -> None:
        self.offers: dict[str, CustomerOffer] = {}

    async def get_by_number(self, offer_number: str) -> StoredOffer | None:
        offer = self.offers.get(offer_number)
        return StoredOffer(offer=offer, created=False) if offer is not None else None

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> StoredOffer:
        created = offer.offer_number not in self.offers
        self.offers[offer.offer_number] = offer
        return StoredOffer(offer=offer, created=created)

    async def get(self, offer_id: Any) -> StoredOffer | None:
        for offer in self.offers.values():
            if offer.id == offer_id:
                return StoredOffer(offer=offer, created=False)
        return None

    async def list(self, **kwargs: Any) -> list[CustomerOffer]:
        return list(self.offers.values())

    async def count(self, **kwargs: Any) -> int:
        return len(self.offers)


class FakeQuotationSyncRepository:
    def __init__(self) -> None:
        self.jobs: dict[UUID, Any] = {}

    async def enqueue(
        self,
        offer_id: UUID,
        *,
        offer_number: str,
        max_attempts: int = 6,
        commit: bool = True,
    ) -> tuple[Any, bool]:
        existing = self.jobs.get(offer_id)
        if existing is not None:
            return existing, False
        job = SimpleNamespace(
            id=uuid4(),
            offer_id=offer_id,
            offer_number=offer_number,
            status="pending",
            attempts=0,
            max_attempts=max_attempts,
        )
        self.jobs[offer_id] = job
        return job, True


class FakeObjectStorage:
    """Minimal storage stub so approval routes never construct a Minio client."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def exists(self, object_name: str) -> bool:
        return object_name in self.objects

    async def get_bytes(self, object_name: str) -> bytes:
        return self.objects[object_name]

    async def put_bytes(
        self,
        object_name: str,
        data: bytes,
        *,
        content_type: str | None = None,
    ) -> None:
        self.objects[object_name] = data


@pytest.fixture()
def api() -> Any:
    app = create_app(SETTINGS, run_startup_checks=False)
    session = FakeSession()
    tender_repository = FakeTenderRepository(make_tender())
    audit = FakeAudit()
    integrations = FakeIntegrationRepository()
    quote_repository = FakeQuoteRepository()
    n8n = FakeN8n(SETTINGS)
    erpnext = FakeERPNext()
    offers = FakeOfferRepository()
    sync_jobs = FakeQuotationSyncRepository()
    email_accounts = FakeEmailAccounts()

    async def fake_session() -> Any:
        yield session

    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[get_tender_repository] = lambda: tender_repository
    app.dependency_overrides[get_private_purchases_service] = lambda: FakePrivateService()
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_integration_repository] = lambda: integrations
    app.dependency_overrides[get_supplier_quote_repository] = lambda: quote_repository
    app.dependency_overrides[get_n8n_client] = lambda: n8n
    app.dependency_overrides[get_email_account_service] = lambda: email_accounts
    app.dependency_overrides[get_erpnext_client] = lambda: erpnext
    app.dependency_overrides[get_offer_repository] = lambda: offers
    app.dependency_overrides[get_quotation_sync_repository] = lambda: sync_jobs
    app.dependency_overrides[get_object_storage] = lambda: FakeObjectStorage()
    app.dependency_overrides[get_workflow_checkpointer] = lambda: None

    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            app=app,
            session=session,
            tender=tender_repository.tender,
            audit=audit,
            integrations=integrations,
            quotes=quote_repository,
            n8n=n8n,
            erpnext=erpnext,
            offers=offers,
            sync_jobs=sync_jobs,
            email_accounts=email_accounts,
        )


def _dispatch_headers(key: str = "rfq-key-0001") -> dict[str, str]:
    return {**auth(SALES_TOKEN), "Idempotency-Key": key}


def test_rfq_dispatch_rejects_a_tender_owned_by_another_sales_user(api: Any) -> None:
    api.tender.owner = "sales-b"
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [{"name": "Hygiene Gross GmbH", "email": "sales@example.com"}],
    }

    response = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-key-owner-check"),
    )

    assert response.status_code == 403
    assert "tenders they own" in response.text
    assert api.n8n.calls == []


def test_rfq_dispatch_is_idempotent_and_signed(api: Any) -> None:
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [{"name": "Hygiene Gross GmbH", "email": "sales@example.com"}],
        "notes": "Please quote by Friday",
    }

    first = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers(),
    )
    second = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers(),
    )

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "dispatched"
    assert first.json()["webhook_status"] == 202
    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True
    assert len(api.n8n.calls) == 1
    assert api.n8n.calls[0]["payload"]["tender"]["items"][0]["position_number"] == "1.1"
    assert api.n8n.calls[0]["payload"]["suppliers"][0]["email"] == "sales@example.com"
    assert api.audit.entries[-1]["event_type"].value == "RFQ_DISPATCHED"
    assert api.integrations.records["rfq-key-0001"].status == "succeeded"


def test_rfq_dispatch_rejects_key_reuse_and_missing_key(api: Any) -> None:
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [{"name": "Hygiene Gross GmbH", "email": "sales@example.com"}],
    }
    assert (
        api.client.post(
            "/api/v1/integrations/rfq/dispatch",
            json=payload,
            headers=_dispatch_headers(),
        ).status_code
        == 200
    )

    changed = {**payload, "notes": "different payload"}
    conflict = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=changed,
        headers=_dispatch_headers(),
    )
    assert conflict.status_code == 409
    assert "different payload" in conflict.text

    missing = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=auth(SALES_TOKEN),
    )
    assert missing.status_code == 400
    assert "Idempotency-Key" in missing.text


def test_smtp_rfq_dispatch_sends_each_recipient_and_records_success(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "rfq_dispatch_transport", "smtp")
    smtp = FakeSmtp()
    api.app.dependency_overrides[get_smtp_notifier] = lambda: smtp
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [
            {"name": "Hygiene Gross GmbH", "email": "sales@example.com", "contact_name": "Anna"},
            {"name": "Paper Trade AG", "email": "rfq@example.org"},
        ],
        "notes": "Please quote by Friday",
    }

    first = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-smtp-0001"),
    )
    second = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-smtp-0001"),
    )

    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "sent"
    assert body["dispatch_status"] == "SENT"
    assert body["transport"] == "smtp"
    assert body["recipient_count"] == 2
    assert [call["recipient"] for call in smtp.calls] == [
        "sales@example.com",
        "rfq@example.org",
    ]
    assert second.status_code == 200
    assert second.json()["replayed"] is True
    assert len(smtp.calls) == 2
    assert len(api.email_accounts.outbound) == 2
    assert body["email_message_ids"] == ["smtp-copy-1", "smtp-copy-2"]
    first_copy = api.email_accounts.outbound[0]
    assert first_copy["to_emails"] == ("sales@example.com",)
    assert first_copy["tender_id"] == api.tender.id
    assert first_copy["channel"] == "smtp"
    assert "T-1" in first_copy["subject"]
    assert "T-1" in first_copy["body_text"]
    assert api.integrations.records["rfq-smtp-0001"].status == "succeeded"
    assert api.audit.entries[-1]["payload"]["transport"] == "smtp"
    assert api.audit.entries[-1]["payload"]["status"] == "SENT"
    assert api.audit.entries[-1]["payload"]["email_message_ids"] == [
        "smtp-copy-1",
        "smtp-copy-2",
    ]


def test_smtp_private_rfq_logs_outbound_copy_and_private_audit(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "rfq_dispatch_transport", "smtp")
    smtp = FakeSmtp()
    api.app.dependency_overrides[get_smtp_notifier] = lambda: smtp
    private_id = uuid4()
    payload = {
        "private_purchase_id": str(private_id),
        "suppliers": [{"name": "Hygiene Gross GmbH", "email": "sales@example.com"}],
        "notes": "Private RFQ",
    }

    response = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-private-smtp"),
    )

    assert response.status_code == 200, response.text
    assert len(smtp.calls) == 1
    assert len(api.email_accounts.outbound) == 1
    copy = api.email_accounts.outbound[0]
    assert copy["tender_id"] is None
    assert copy["private_purchase_id"] == private_id
    assert len(response.json()["email_message_ids"]) == 1
    audit_entry = api.audit.entries[-1]
    assert audit_entry["event_type"] is AuditEventType.RFQ_DISPATCHED
    assert audit_entry["entity_type"] == "private_opportunity"
    assert audit_entry["entity_id"] == str(private_id)


def test_rfq_dispatch_can_override_the_server_transport_per_request(api: Any) -> None:
    smtp = FakeSmtp()
    api.app.dependency_overrides[get_smtp_notifier] = lambda: smtp
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [{"name": "Hygiene Gross GmbH", "email": "sales@example.com"}],
        "transport": "smtp",
    }

    response = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-transport-override"),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transport"] == "smtp"
    assert body["dispatch_status"] == "SENT"
    assert len(smtp.calls) == 1
    assert api.n8n.calls == []
    assert len(api.email_accounts.outbound) == 1
    assert api.integrations.records["rfq-transport-override"].operation == "smtp.rfq.dispatch"
    assert api.audit.entries[-1]["payload"]["transport"] == "smtp"


def test_zoho_oauth_rfq_dispatch_sends_each_supplier_and_links_tender(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "rfq_dispatch_transport", "zoho_oauth")
    monkeypatch.setattr(SETTINGS, "zoho_oauth_client_id", "zoho-client-id")
    monkeypatch.setattr(SETTINGS, "zoho_oauth_client_secret", SecretStr("zoho-client-secret"))
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [
            {"name": "Hygiene Gross GmbH", "email": "sales@example.com", "contact_name": "Anna"},
            {"name": "Paper Trade AG", "email": "rfq@example.org"},
        ],
        "notes": "Please quote by Friday",
    }
    response = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-zoho-0001"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transport"] == "zoho_oauth"
    assert body["dispatch_status"] == "SENT"
    assert body["recipients"] == ["sales@example.com", "rfq@example.org"]
    assert body["provider_message_ids"] == ["zoho-1", "zoho-2"]
    assert len(api.email_accounts.calls) == 2
    first = api.email_accounts.calls[0]
    assert first["to_emails"] == ("sales@example.com",)
    assert "T-1" in first["subject"]
    assert "T-1" in first["body_text"]
    assert "sales@oneeuro.net" in first["body_text"]
    assert "rechnung@bayerclean.de" not in first["body_text"]
    assert first["tender_id"] == api.tender.id
    assert api.audit.entries[-1]["payload"]["transport"] == "zoho_oauth"


def test_smtp_rfq_dispatch_marks_failure_with_clear_error(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SETTINGS, "rfq_dispatch_transport", "smtp")
    smtp = FakeSmtp(fail=True)
    api.app.dependency_overrides[get_smtp_notifier] = lambda: smtp
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [{"name": "Hygiene Gross GmbH", "email": "sales@example.com"}],
    }

    response = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=_dispatch_headers("rfq-smtp-fail"),
    )

    assert response.status_code == 502
    assert "SMTP RFQ dispatch failed" in response.text
    assert "connection refused" in response.text
    detail = response.json()["detail"]
    assert isinstance(detail, dict)
    assert detail["partial"] is False
    assert detail["succeeded"] == []
    assert detail["failed"] == ["sales@example.com"]
    record = api.integrations.records["rfq-smtp-fail"]
    assert record.status == "failed"
    assert record.response is not None
    assert record.response["deliveries"][0]["status"] == "failed"


def test_smtp_rfq_partial_failure_retry_skips_delivered_recipients(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "rfq_dispatch_transport", "smtp")

    class FlakySmtp(FakeSmtp):
        def __init__(self) -> None:
            super().__init__()
            self.attempts: list[str] = []

        async def send_rfq(self, recipient: str, **kwargs: Any) -> None:
            self.attempts.append(recipient)
            if recipient == "rfq@example.org" and self.attempts.count(recipient) == 1:
                raise SmtpError("SMTP delivery failed: temporary rejection")
            self.calls.append({"recipient": recipient, **kwargs})

    smtp = FlakySmtp()
    api.app.dependency_overrides[get_smtp_notifier] = lambda: smtp
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [
            {
                "supplier_id": "11111111-1111-4111-8111-111111111111",
                "name": "Hygiene Gross GmbH",
                "email": "sales@example.com",
            },
            {"name": "Paper Trade AG", "email": "rfq@example.org"},
        ],
    }
    headers = _dispatch_headers("rfq-smtp-partial")

    first = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=headers,
    )
    assert first.status_code == 502, first.text
    detail = first.json()["detail"]
    assert isinstance(detail, dict)
    assert detail["message"].startswith("SMTP RFQ dispatch failed")
    assert detail["partial"] is True
    assert detail["succeeded"] == ["sales@example.com"]
    assert detail["failed"] == ["rfq@example.org"]
    assert [item["status"] for item in detail["deliveries"]] == ["sent", "failed"]
    record = api.integrations.records["rfq-smtp-partial"]
    assert record.status == "failed"
    assert record.response is not None
    assert record.response["partial"] is True
    assert record.response["succeeded"] == ["sales@example.com"]
    assert record.response["failed"] == ["rfq@example.org"]
    assert [item["status"] for item in record.response["deliveries"]] == ["sent", "failed"]
    assert record.response["deliveries"][0]["supplier_id"] == "11111111-1111-4111-8111-111111111111"
    assert len(api.email_accounts.outbound) == 1
    partial_audit = api.audit.entries[-1]
    assert partial_audit["event_type"] is AuditEventType.RFQ_DISPATCHED
    assert partial_audit["payload"]["partial"] is True
    assert partial_audit["payload"]["status"] == "PARTIAL"
    assert partial_audit["payload"]["succeeded"] == ["sales@example.com"]
    assert partial_audit["payload"]["failed"] == ["rfq@example.org"]
    assert [item["status"] for item in partial_audit["payload"]["deliveries"]] == [
        "sent",
        "failed",
    ]
    audit_count_after_partial = len(api.audit.entries)

    second = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=headers,
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert [item["status"] for item in body["deliveries"]] == ["sent", "sent"]
    assert smtp.attempts.count("sales@example.com") == 1
    assert smtp.attempts.count("rfq@example.org") == 2
    assert len(api.email_accounts.outbound) == 2
    assert api.integrations.records["rfq-smtp-partial"].status == "succeeded"
    assert len(api.audit.entries) == audit_count_after_partial + 1
    audit_payload = api.audit.entries[-1]["payload"]
    assert audit_payload.get("partial") is not True
    assert [item["status"] for item in audit_payload["deliveries"]] == ["sent", "sent"]


def test_zoho_oauth_rfq_partial_failure_records_audit_and_retry_skips_sent(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "rfq_dispatch_transport", "zoho_oauth")
    monkeypatch.setattr(SETTINGS, "zoho_oauth_client_id", "zoho-client-id")
    monkeypatch.setattr(SETTINGS, "zoho_oauth_client_secret", SecretStr("zoho-client-secret"))

    class FlakyZoho(FakeEmailAccounts):
        def __init__(self) -> None:
            super().__init__()
            self.attempts: list[str] = []

        async def send_message(self, account_id: UUID, **kwargs: Any) -> Any:
            recipient = kwargs["to_emails"][0]
            self.attempts.append(recipient)
            if recipient == "rfq@example.org" and self.attempts.count(recipient) == 1:
                raise EmailAccountServiceError("Zoho send failed: temporary throttle")
            return await super().send_message(account_id, **kwargs)

    zoho = FlakyZoho()
    api.app.dependency_overrides[get_email_account_service] = lambda: zoho
    payload = {
        "tender_id": str(api.tender.id),
        "suppliers": [
            {"name": "Hygiene Gross GmbH", "email": "sales@example.com", "contact_name": "Anna"},
            {"name": "Paper Trade AG", "email": "rfq@example.org"},
        ],
    }
    headers = _dispatch_headers("rfq-zoho-partial")

    first = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=headers,
    )
    assert first.status_code == 502, first.text
    detail = first.json()["detail"]
    assert isinstance(detail, dict)
    assert detail["message"].startswith("Zoho OAuth RFQ dispatch failed")
    assert detail["partial"] is True
    assert detail["succeeded"] == ["sales@example.com"]
    assert detail["failed"] == ["rfq@example.org"]
    assert [item["status"] for item in detail["deliveries"]] == ["sent", "failed"]
    record = api.integrations.records["rfq-zoho-partial"]
    assert record.status == "failed"
    assert record.response is not None
    assert record.response["provider_message_ids"] == ["zoho-1"]
    partial_audit = api.audit.entries[-1]
    assert partial_audit["event_type"] is AuditEventType.RFQ_DISPATCHED
    assert partial_audit["payload"]["partial"] is True
    assert partial_audit["payload"]["succeeded"] == ["sales@example.com"]
    assert partial_audit["payload"]["failed"] == ["rfq@example.org"]
    audit_count_after_partial = len(api.audit.entries)

    second = api.client.post(
        "/api/v1/integrations/rfq/dispatch",
        json=payload,
        headers=headers,
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["provider_message_ids"] == ["zoho-1", "zoho-2"]
    assert [item["status"] for item in body["deliveries"]] == ["sent", "sent"]
    assert zoho.attempts.count("sales@example.com") == 1
    assert zoho.attempts.count("rfq@example.org") == 2
    assert len(api.audit.entries) == audit_count_after_partial + 1
    assert api.audit.entries[-1]["payload"].get("partial") is not True


def _signed_callback(body: bytes, *, timestamp: int | None = None) -> dict[str, str]:
    stamp = int(time.time()) if timestamp is None else timestamp
    return {
        "Content-Type": "application/json",
        "Idempotency-Key": "quote-key-0001",
        "X-Yasmina-Timestamp": str(stamp),
        "X-Yasmina-Signature": sign_body(N8N_SECRET, body, stamp),
    }


def test_supplier_quote_callback_requires_valid_signature(api: Any) -> None:
    body = json.dumps({"event_id": "evt-1", "quotes": [make_quote().model_dump(mode="json")]}).encode()
    headers = _signed_callback(body)
    headers["X-Yasmina-Signature"] = "sha256=" + "0" * 64

    rejected = api.client.post(
        "/api/v1/integrations/n8n/supplier-quotes",
        content=body,
        headers=headers,
    )

    assert rejected.status_code == 401
    assert "invalid" in rejected.text
    assert api.quotes.saved == []

    stale = _signed_callback(body, timestamp=int(time.time()) - 301)
    expired = api.client.post(
        "/api/v1/integrations/n8n/supplier-quotes",
        content=body,
        headers=stale,
    )
    assert expired.status_code == 401
    assert "replay window" in expired.text


def test_supplier_quote_callback_ingests_and_replays(api: Any) -> None:
    body = json.dumps({"event_id": "evt-1", "quotes": [make_quote().model_dump(mode="json")]}).encode()
    headers = _signed_callback(body)

    first = api.client.post(
        "/api/v1/integrations/n8n/supplier-quotes",
        content=body,
        headers=headers,
    )
    second = api.client.post(
        "/api/v1/integrations/n8n/supplier-quotes",
        content=body,
        headers=headers,
    )

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "received"
    assert first.json()["created"] == [True]
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert len(api.quotes.saved) == 1
    assert api.integrations.records["quote-key-0001"].status == "succeeded"
    assert api.audit.entries[-1]["event_type"].value == "SUPPLIER_QUOTE_INGESTED"


def test_approval_creates_erpnext_quotation(api: Any) -> None:
    draft = make_offer().model_copy(update={"owner": "sales-a"})
    api.offers.offers[draft.offer_number] = draft
    signed = sign_offer(draft, PRIVATE_KEY, approver="C. Mueller", approved_at=NOW)

    response = api.client.post(
        "/api/v1/approvals/approve",
        json={
            "offer": signed.model_dump(mode="json"),
            "approved_at": "2026-01-15T09:00:00Z",
        },
        headers=auth(APPROVER_TOKEN),
    )

    assert response.status_code == 200, response.text
    assert response.json()["erpnext"]["status"] == "queued"
    assert response.json()["offer"]["erpnext_quotation_name"] is None
    assert len(api.erpnext.offers) == 0
    assert len(api.sync_jobs.jobs) == 1
    assert [entry["event_type"] for entry in api.audit.entries] == [AuditEventType.OFFER_APPROVED]
    assert api.audit.entries[0]["payload"]["erpnext_status"] == "queued"
