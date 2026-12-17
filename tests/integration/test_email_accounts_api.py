"""Email-account API tests with mocked state/service dependencies."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from src.api.deps import (
    get_email_account_repository,
    get_email_account_service,
    get_email_message_repository,
    get_email_oauth_state_store,
    get_session,
    get_tender_repository,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.models.enums import EmailDirection
from src.repositories.email_repository import (
    ConnectedEmailAccountView,
    EmailMessageView,
)
from src.services.email_accounts import (
    EmailAccountServiceError,
    EmailAttachmentBlocked,
    EmailAttachmentData,
    EmailAttachmentUnavailable,
    EmailLinkError,
    EmailNotFoundError,
    EmailReparseError,
    EmailReparseOutcome,
    EmailSyncResult,
)
from src.services.email_oauth import (
    InMemoryOAuthStateStore,
    build_state_nonce,
    verify_oauth_state,
)

NOW = datetime.now(UTC)
ACCOUNT_ID = uuid4()


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="email-api-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
        app_secret_key="email-api-state-secret",
        zoho_oauth_client_id="zoho-client",
        zoho_oauth_client_secret="zoho-secret",
        zoho_oauth_redirect_uri="http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback",
        frontend_base_url="http://127.0.0.1:5173",
    )


ACCOUNT = ConnectedEmailAccountView(
    id=ACCOUNT_ID,
    provider="zoho_mail",
    region_domain="eu",
    email_address="sales@oneeuro.net",
    display_name="Sales",
    provider_account_id="42",
    scopes=("ZohoMail.accounts.READ", "ZohoMail.messages.ALL"),
    token_expires_at=NOW + timedelta(hours=1),
    sync_cursor=None,
    status="active",
    last_error=None,
    last_synced_at=None,
    is_default_sender=True,
    connected_by="admin",
    created_at=NOW,
    updated_at=NOW,
)

MESSAGE = EmailMessageView(
    id=uuid4(),
    account_id=ACCOUNT_ID,
    provider_message_id="m-1",
    provider_thread_id="t-1",
    folder_id="inbox",
    direction="inbound",
    from_email="supplier@example.de",
    from_name="Supplier",
    to_emails=("sales@oneeuro.net",),
    cc_emails=(),
    subject="RFQ TENDER-1",
    snippet="We can offer.",
    body_text="We can offer.",
    received_at=NOW,
    is_unread=True,
    has_attachments=True,
    attachments=(
        {
            "attachment_id": "a-1",
            "filename": "angebot.pdf",
            "content_type": "application/pdf",
            "size": 2048,
            "inline": False,
            "supported": True,
            "scan_status": "clean",
            "text_status": "extracted",
            "text_chars": 1200,
            "page_count": 2,
            "table_count": 1,
            "ocr_pages": 0,
            "error": None,
        },
        {
            "attachment_id": "a-2",
            "filename": "scan.pdf",
            "content_type": "application/pdf",
            "size": 4096,
            "inline": False,
            "supported": True,
            "scan_status": "clean",
            "text_status": "no_text",
            "text_chars": 0,
            "page_count": 1,
            "table_count": 0,
            "ocr_pages": 0,
            "error": "PDF has no text layer (scanned image); OCR is unavailable on this host",
        },
    ),
    parsed_quote_json={
        "line_items": [
            {
                "position_number": "1",
                "description": "Toilettenpapier",
                "quantity": "10",
                "unit": "Karton",
                "unit_price_net": "25.60",
                "total_net": "256.00",
                "source": "email_html",
            }
        ],
        "total_amount_net": "256.00",
        "confidence": 0.9,
        "source_evidence": ["email_html: row"],
    },
    quote_parse_status="extracted",
    draft_offer_id=uuid4(),
    draft_offer_number="DRAFT-ABC123",
    draft_offer_status="DRAFT",
    supplier_quote_id=uuid4(),
    supplier_quote_reference="Q-4711",
    supplier_quote_status="RECEIVED",
    matched_supplier_id=uuid4(),
    matched_supplier_name="Supplier GmbH",
    matched_tender_id=uuid4(),
    matched_tender_number="TENDER-1",
    created_at=NOW,
)


class FakeSession:
    async def get(self, model: object, key: object) -> None:
        return None


class FakeAccountRepository:
    async def list_accounts(self):
        return [ACCOUNT]

    async def message_counts(self):
        return {ACCOUNT_ID: 1}


class FakeMessageRepository:
    def __init__(self) -> None:
        self.filters: dict[str, object] = {}
        self.marked: list[object] = []

    async def list_messages(self, **kwargs):
        self.filters = kwargs
        return [MESSAGE]

    async def count_messages(self, **kwargs):
        return 1

    async def get(self, message_id):
        return SimpleNamespace(id=message_id, matched_tender_id=MESSAGE.matched_tender_id)

    async def mark_read(self, message_id):
        self.marked.append(message_id)
        return SimpleNamespace(id=message_id, is_unread=False)


class FakeTenderRepository:
    def __init__(self, owner: str | None = "admin-user") -> None:
        self.owner = owner
        self.calls: list[object] = []

    async def get(self, tender_id):
        self.calls.append(tender_id)
        return SimpleNamespace(tender=SimpleNamespace(id=tender_id, owner=self.owner))


class FakeService:
    def __init__(self) -> None:
        self.connected: list[tuple[str, str, str]] = []
        self.synced: list[object] = []
        self.sent: list[dict[str, object]] = []
        self.disconnected: list[object] = []
        self.reparsed: list[tuple[object, str]] = []
        self.linked: list[tuple[object, object, str]] = []
        self.attachments: list[tuple[object, str, str, bool]] = []

    async def connect_code(self, code: str, *, actor: str, region_domain: str):
        self.connected.append((code, actor, region_domain))
        return ACCOUNT

    async def sync_account(self, account_id, *, actor: str):
        self.synced.append((account_id, actor))
        return EmailSyncResult(
            account_id=ACCOUNT_ID,
            fetched=1,
            stored=1,
            supplier_linked=1,
            tender_linked=1,
            last_received_at=NOW,
        )

    async def send_message(self, account_id, **kwargs):
        self.sent.append({"account_id": account_id, **kwargs})
        return MESSAGE

    async def reparse_message(self, message_id, *, actor: str):
        self.reparsed.append((message_id, actor))
        return MESSAGE, True, True

    async def link_message_to_tender(self, message_id, *, tender_id, actor: str):
        self.linked.append((message_id, tender_id, actor))
        return MESSAGE, True, True

    async def attachment_bytes(
        self,
        message_id,
        attachment_id,
        *,
        actor: str,
        download: bool = False,
    ):
        self.attachments.append((message_id, attachment_id, actor, download))
        if attachment_id == "missing":
            raise EmailNotFoundError("attachment not found")
        if attachment_id == "infected":
            raise EmailAttachmentBlocked("attachment failed the malware scan (Eicar-Test)")
        if attachment_id == "offline":
            raise EmailAttachmentUnavailable(
                "attachment malware scan is currently unavailable; refusing to open it"
            )
        if attachment_id == "broken":
            raise EmailAccountServiceError("attachment download failed: Zoho 500")
        return EmailAttachmentData(
            data=b"%PDF-1.4 quote body",
            filename="angebot.pdf",
            content_type="application/pdf",
        )

    async def disconnect(self, account_id, *, actor: str):
        self.disconnected.append((account_id, actor))
        return ACCOUNT


class FailingSyncService(FakeService):
    async def sync_account(self, account_id, *, actor: str):
        raise EmailAccountServiceError("Mailbox sync failed: Zoho Mail API returned 403 (FORBIDDEN)")


class RejectingLinkService(FakeService):
    async def link_message_to_tender(self, message_id, *, tender_id, actor: str):
        raise EmailLinkError("only inbound supplier messages can be linked to a tender")


def make_client() -> tuple[TestClient, FakeMessageRepository, FakeService, Settings, InMemoryOAuthStateStore]:
    settings = make_settings()
    messages = FakeMessageRepository()
    service = FakeService()
    store = InMemoryOAuthStateStore()
    app = create_app(settings, run_startup_checks=False)
    app.dependency_overrides[get_session] = lambda: FakeSession()
    app.dependency_overrides[get_email_account_repository] = lambda: FakeAccountRepository()
    app.dependency_overrides[get_email_message_repository] = lambda: messages
    app.dependency_overrides[get_email_account_service] = lambda: service
    app.dependency_overrides[get_email_oauth_state_store] = lambda: store
    tenders = FakeTenderRepository()
    app.dependency_overrides[get_tender_repository] = lambda: tenders
    app.state.test_tender_repository = tenders
    return TestClient(app), messages, service, settings, store


def auth(settings: Settings, role: Role = Role.ADMIN) -> dict[str, str]:
    token = create_access_token(settings, "admin-user", [role])
    return {"Authorization": f"Bearer {token}"}


def test_list_accounts_never_exposes_tokens() -> None:
    client, _, _, settings, _ = make_client()
    with client:
        response = client.get("/api/v1/email-accounts", headers=auth(settings))
    assert response.status_code == 200
    payload = response.json()
    assert payload["oauth_configured"] is True
    assert payload["redirect_uri"].endswith("/zoho/callback")
    assert payload["accounts"][0]["email_address"] == "sales@oneeuro.net"
    assert "encrypted_access_token" not in payload["accounts"][0]
    assert "encrypted_refresh_token" not in payload["accounts"][0]
    assert "access_token" not in payload["accounts"][0]
    assert "refresh_token" not in payload["accounts"][0]


def test_list_accounts_is_available_to_sales_without_exposing_tokens() -> None:
    client, _, _, settings, _ = make_client()
    with client:
        response = client.get(
            "/api/v1/email-accounts",
            headers=auth(settings, Role.SALES),
        )
    assert response.status_code == 200
    account = response.json()["accounts"][0]
    assert account["email_address"] == "sales@oneeuro.net"
    assert "encrypted_access_token" not in account
    assert "access_token" not in account


def test_authorize_builds_zoho_eu_consent_url_and_requires_admin() -> None:
    client, _, _, settings, store = make_client()
    with client:
        forbidden = client.post(
            "/api/v1/email-accounts/zoho/authorize",
            headers=auth(settings, Role.SALES),
        )
        response = client.post(
            "/api/v1/email-accounts/zoho/authorize",
            headers=auth(settings),
        )
    assert forbidden.status_code == 403
    assert response.status_code == 200
    payload = response.json()
    assert payload["authorization_url"].startswith("https://accounts.zoho.eu/oauth/v2/auth?")
    assert "access_type=offline" in payload["authorization_url"]
    assert "prompt=consent" in payload["authorization_url"]
    assert "state=" in payload["authorization_url"]
    assert payload["expires_in"] == 600
    assert verify_oauth_state(payload["state"], settings) in store._values


def test_callback_rejects_invalid_and_replayed_state_and_connects_once() -> None:
    client, _, service, settings, store = make_client()
    with client:
        invalid = client.get(
            "/api/v1/email-accounts/zoho/callback",
            params={"code": "code-1", "state": "bad.state"},
            follow_redirects=False,
        )
        assert invalid.status_code == 303
        assert "invalid_oauth_state" in invalid.headers["location"]

        nonce, state = build_state_nonce(settings)
        import asyncio

        asyncio.run(store.set(nonce, {"actor": "admin"}, ttl_seconds=600))
        connected = client.get(
            "/api/v1/email-accounts/zoho/callback",
            params={"code": "code-1", "state": state},
            follow_redirects=False,
        )
        assert connected.status_code == 303
        assert connected.headers["location"].endswith("/email-accounts?connected=1")
        assert service.connected == [("code-1", "admin", "eu")]

        replayed = client.get(
            "/api/v1/email-accounts/zoho/callback",
            params={"code": "code-1", "state": state},
            follow_redirects=False,
        )
        assert replayed.status_code == 303
        assert "expired_or_replayed" in replayed.headers["location"]


def test_sync_send_messages_and_disconnect() -> None:
    client, messages, service, settings, _ = make_client()
    headers = auth(settings)
    with client:
        synced = client.post(
            f"/api/v1/email-accounts/{ACCOUNT_ID}/sync",
            headers=headers,
        )
        listed = client.get(
            "/api/v1/email-accounts/messages",
            headers=headers,
            params={
                "direction": "inbound",
                "supplier_replies": "true",
                "unlinked": "true",
                "tender_id": str(MESSAGE.matched_tender_id),
            },
        )
        sent = client.post(
            f"/api/v1/email-accounts/{ACCOUNT_ID}/send",
            headers=headers,
            json={
                "to_emails": ["supplier@example.de"],
                "cc_emails": [],
                "subject": "Re: RFQ TENDER-1",
                "body_text": "Thank you.",
                "reply_to_message_id": str(MESSAGE.id),
                "tender_id": str(MESSAGE.matched_tender_id),
            },
        )
        disconnected = client.delete(
            f"/api/v1/email-accounts/{ACCOUNT_ID}",
            headers=headers,
        )
    assert synced.status_code == 200
    assert synced.json()["stored"] == 1
    assert listed.status_code == 200
    assert listed.json()["messages"][0]["matched_tender_number"] == "TENDER-1"
    assert listed.json()["messages"][0]["quote_parse_status"] == "extracted"
    assert listed.json()["messages"][0]["draft_offer_number"] == "DRAFT-ABC123"
    assert listed.json()["messages"][0]["parsed_quote"]["line_items"][0]["unit_price_net"] == "25.60"
    attachments = listed.json()["messages"][0]["attachments"]
    assert attachments[0]["filename"] == "angebot.pdf"
    assert attachments[0]["text_status"] == "extracted"
    assert attachments[0]["text_chars"] == 1200
    assert attachments[1]["text_status"] == "no_text"
    assert attachments[1]["error"].startswith("PDF has no text layer")
    assert messages.filters["direction"] is EmailDirection.INBOUND
    assert messages.filters["supplier_replies"] is True
    assert messages.filters["unlinked_only"] is True
    assert sent.status_code == 200
    assert sent.json()["message"]["id"] == str(MESSAGE.id)
    assert service.sent[0]["to_emails"] == ("supplier@example.de",)
    assert disconnected.status_code == 200
    assert disconnected.json()["status"] == "disconnected"


def test_sync_status_and_manual_reparse_for_sales() -> None:
    client, _, service, settings, _ = make_client()
    headers = auth(settings, Role.SALES)
    with client:
        status = client.get("/api/v1/email-accounts/sync-status", headers=headers)
        reparsed = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/reparse",
            headers=headers,
        )
    assert status.status_code == 200, status.text
    assert status.json()["sync_due_after_seconds"] == 120
    assert status.json()["accounts"][0]["email_address"] == "sales@oneeuro.net"
    assert reparsed.status_code == 200, reparsed.text
    assert reparsed.json()["status"] == "extracted"
    assert reparsed.json()["supplier_quote_created"] is True
    assert reparsed.json()["supplier_quote_id"] == str(MESSAGE.supplier_quote_id)
    assert reparsed.json()["draft_offer_created"] is False
    assert reparsed.json()["message"]["supplier_quote_id"] == str(MESSAGE.supplier_quote_id)
    assert service.reparsed == [(MESSAGE.id, "admin-user")]


def test_link_unlinked_email_to_tender_for_sales_and_admin_only() -> None:
    client, _, service, settings, _ = make_client()
    tender_id = uuid4()
    with client:
        forbidden = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/link",
            json={"tender_id": str(tender_id)},
            headers=auth(settings, Role.APPROVER),
        )
        linked = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/link",
            json={"tender_id": str(tender_id)},
            headers=auth(settings, Role.SALES),
        )

    assert forbidden.status_code == 403
    assert linked.status_code == 200, linked.text
    body = linked.json()
    assert body["status"] == "extracted"
    assert body["supplier_quote_created"] is True
    assert body["tender_id"] == str(tender_id)
    assert body["message"]["matched_tender_number"] == "TENDER-1"
    assert service.linked == [(MESSAGE.id, tender_id, "admin-user")]


def test_sales_only_cannot_reparse_or_link_owned_tender_messages() -> None:
    client, _, service, settings, _ = make_client()
    client.app.state.test_tender_repository.owner = "another-sales"
    headers = auth(settings, Role.SALES)
    with client:
        reparsed = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/reparse",
            headers=headers,
        )
        linked = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/link",
            json={"tender_id": str(uuid4())},
            headers=headers,
        )
    assert reparsed.status_code == 403
    assert linked.status_code == 403
    assert service.reparsed == []
    assert service.linked == []


def test_link_email_rejects_non_inbound_messages() -> None:
    client, _, _, settings, _ = make_client()
    client.app.dependency_overrides[get_email_account_service] = lambda: RejectingLinkService()
    with client:
        response = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/link",
            json={"tender_id": str(uuid4())},
            headers=auth(settings, Role.ADMIN),
        )
    assert response.status_code == 422
    assert "inbound" in response.json()["detail"]


def test_reparse_rejects_outbound_messages_and_reports_skip_metadata() -> None:
    client, _, _, settings, _ = make_client()

    class OutboundReparseService(FakeService):
        async def reparse_message(self, message_id, *, actor: str):
            raise EmailReparseError("only inbound supplier messages can be reparsed")

    client.app.dependency_overrides[get_email_account_service] = lambda: OutboundReparseService()
    with client:
        rejected = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/reparse",
            headers=auth(settings, Role.ADMIN),
        )
    assert rejected.status_code == 422
    assert "inbound" in rejected.json()["detail"]

    class SkippedReparseService(FakeService):
        async def reparse_message(self, message_id, *, actor: str):
            return EmailReparseOutcome(
                MESSAGE,
                False,
                True,
                updated=False,
                skipped_reason="accepted supplier quote is immutable and was not overwritten",
                warning="kept the previously extracted quote",
            )

    client.app.dependency_overrides[get_email_account_service] = lambda: SkippedReparseService()
    with client:
        skipped = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/reparse",
            headers=auth(settings, Role.ADMIN),
        )
    assert skipped.status_code == 200, skipped.text
    body = skipped.json()
    assert body["status"] == "extracted"
    assert body["updated"] is False
    assert "accepted supplier quote" in body["skipped_reason"]
    assert "previous" in body["warning"]


def test_mark_supplier_reply_read_for_all_mailbox_roles() -> None:
    client, messages, _, settings, _ = make_client()
    for role in (Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER):
        with client:
            response = client.post(
                f"/api/v1/email-accounts/messages/{MESSAGE.id}/read",
                headers=auth(settings, role),
            )
        assert response.status_code == 200, response.text
        assert response.json() == {"id": str(MESSAGE.id), "is_unread": False}
    assert messages.marked == [MESSAGE.id] * 4


def test_mark_read_returns_404_for_unknown_message() -> None:
    client, messages, _, settings, _ = make_client()

    async def missing(message_id):
        return None

    messages.mark_read = missing  # type: ignore[method-assign]
    with client:
        response = client.post(
            f"/api/v1/email-accounts/messages/{uuid4()}/read",
            headers=auth(settings),
        )
    assert response.status_code == 404, response.text


def test_sync_failure_returns_structured_502_detail() -> None:
    client, _, _, settings, _ = make_client()
    client.app.dependency_overrides[get_email_account_service] = lambda: FailingSyncService()
    with client:
        response = client.post(
            f"/api/v1/email-accounts/{ACCOUNT_ID}/sync",
            headers=auth(settings),
        )
    assert response.status_code == 502, response.text
    assert "Mailbox sync failed" in response.json()["detail"]
    assert "Zoho Mail API returned 403" in response.json()["detail"]


def test_attachment_view_streams_inline_and_supports_download() -> None:
    client, _, service, settings, _ = make_client()
    headers = auth(settings, Role.SALES)
    with client:
        inline = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/a-1",
            headers=headers,
        )
        download = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/a-1",
            params={"download": "true"},
            headers=headers,
        )

    assert inline.status_code == 200, inline.text
    assert inline.content == b"%PDF-1.4 quote body"
    assert inline.headers["content-type"] == "application/pdf"
    assert inline.headers["content-disposition"].startswith("inline;")
    assert 'filename="angebot.pdf"' in inline.headers["content-disposition"]
    assert inline.headers["x-content-type-options"] == "nosniff"
    assert inline.headers["cache-control"] == "no-store"
    assert download.status_code == 200, download.text
    assert download.headers["content-disposition"].startswith("attachment;")
    assert service.attachments == [
        (MESSAGE.id, "a-1", "admin-user", False),
        (MESSAGE.id, "a-1", "admin-user", True),
    ]


def test_sales_message_rbac_is_owner_scoped_across_message_endpoints() -> None:
    client, messages, service, settings, _ = make_client()
    client.app.state.test_tender_repository.owner = "another-sales"
    headers = auth(settings, Role.SALES)
    with client:
        listed = client.get("/api/v1/email-accounts/messages", headers=headers)
        read = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/read",
            headers=headers,
        )
        attachment = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/a-1",
            headers=headers,
        )
        sent = client.post(
            f"/api/v1/email-accounts/{ACCOUNT_ID}/send",
            headers=headers,
            json={
                "to_emails": ["supplier@example.de"],
                "cc_emails": [],
                "subject": "Re: RFQ",
                "body_text": "No access",
                "reply_to_message_id": str(MESSAGE.id),
                "tender_id": str(MESSAGE.matched_tender_id),
            },
        )
        linked = client.post(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/link",
            json={"tender_id": str(uuid4())},
            headers=headers,
        )

    assert listed.status_code == 200, listed.text
    assert messages.filters["owner"] == "admin-user"
    assert read.status_code == 403
    assert attachment.status_code == 403
    assert sent.status_code == 403
    assert linked.status_code == 403
    assert service.sent == []
    assert service.attachments == []


def test_attachment_view_errors_are_structured() -> None:
    client, _, _, settings, _ = make_client()
    headers = auth(settings, Role.VIEWER)
    with client:
        missing = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/missing",
            headers=headers,
        )
        infected = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/infected",
            headers=headers,
        )
        offline = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/offline",
            headers=headers,
        )
        broken = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/broken",
            headers=headers,
        )
        anonymous = client.get(
            f"/api/v1/email-accounts/messages/{MESSAGE.id}/attachments/a-1",
        )

    assert missing.status_code == 404
    assert infected.status_code == 422
    assert "malware scan" in infected.json()["detail"]
    assert offline.status_code == 503
    assert "scan is currently unavailable" in offline.json()["detail"]
    assert broken.status_code == 502
    assert "download failed" in broken.json()["detail"]
    assert anonymous.status_code == 401
