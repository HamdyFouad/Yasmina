"""Unit & API tests for Phase 1: manual tender intake, private lead conversion, and email -> SupplierQuote."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from src.api.deps import (
    get_audit_service,
    get_private_purchases_service,
    get_session,
    get_tender_repository,
    get_user_repository,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.models.email_quotes import ExtractedQuoteLine, ExtractedSupplierQuote
from src.models.enums import (
    AuditEventType,
    Currency,
    EmailDirection,
    SupplierQuoteStatus,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.schemas import SupplierQuote, Tender
from src.repositories.tender_repository import StoredTender, build_manual_tender
from src.services.email_quote_drafts import upsert_supplier_quote_from_email


def _settings() -> Settings:
    return Settings(
        app_env="test",
        app_secret_key="phase1-test-secret-key-at-least-32-chars!!",
        database_url="postgresql+asyncpg://yasmina:secret@localhost:5432/yasmina",
        rate_limit_enabled=False,
    )


def _auth_headers(settings: Settings, role: Role = Role.ADMIN, sub: str = "admin") -> dict[str, str]:
    token = create_access_token(settings, sub, [role])
    return {"Authorization": f"Bearer {token}"}


class _FakeSession:
    async def get(self, model: object, key: object) -> None:
        del model, key
        return None


class _FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class _FakeUserRepo:
    def __init__(self) -> None:
        self.users = {
            "admin": SimpleNamespace(username="admin", is_active=True),
            "sales1": SimpleNamespace(username="sales1", is_active=True),
            "inactive": SimpleNamespace(username="inactive", is_active=False),
        }

    async def get_by_username(self, username: str) -> Any:
        return self.users.get(username)

    async def is_jti_revoked(self, jti: str) -> bool:
        del jti
        return False


class _FakeTenderRepo:
    def __init__(self) -> None:
        self.stored: dict[UUID, StoredTender] = {}

    async def save(self, tender: Tender, **kwargs: Any) -> StoredTender:
        item = StoredTender(tender=tender)
        self.stored[tender.id] = item
        return item

    async def get(self, tender_id: UUID) -> StoredTender | None:
        return self.stored.get(tender_id)

    async def set_owner(self, tender_id: UUID, owner: str) -> StoredTender:
        current = self.stored[tender_id]
        updated = StoredTender(tender=current.tender.model_copy(update={"owner": owner}))
        self.stored[tender_id] = updated
        return updated


class _FakePrivateService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.opportunity_id = uuid4()

    async def convert_to_tender(self, opportunity_id: UUID, **kwargs: Any) -> dict[str, Any]:
        if opportunity_id != self.opportunity_id:
            raise LookupError("private opportunity not found")
        self.calls.append({"opportunity_id": opportunity_id, **kwargs})
        positions = kwargs.get("positions") or [
            {"pos_nr": "1", "short_text": "Müllsäcke 120L", "quantity": Decimal("50"), "unit": "Karton"}
        ]
        tender = build_manual_tender(
            title=kwargs.get("title") or "Hotel Muster – Private RFQ",
            buyer_name=kwargs.get("buyer_name") or "Hotel Muster GmbH",
            description=kwargs.get("description") or "Private supply inquiry",
            source_portal="PRIVATE_SECTOR",
            owner=kwargs["owner"] if "owner" in kwargs else kwargs["actor"],
            cpv_codes=kwargs.get("cpv_codes") or ["19640000-4"],
            bundesland=kwargs.get("bundesland") or "Niedersachsen",
            positions=positions,
        )
        return {
            "tender_id": str(tender.id),
            "tender": tender.model_dump(mode="json"),
            "opportunity": {
                "id": str(opportunity_id),
                "company_name": "Hotel Muster GmbH",
                "status": "promoted",
                "linked_tender_id": str(tender.id),
            },
            "created": True,
        }


def test_build_manual_tender_normalizes_german_units_and_cpv() -> None:
    tender = build_manual_tender(
        title="Hygiene Bedarf Q1",
        buyer_name="Klinik Nord GmbH",
        source_portal="PRIVATE_SECTOR",
        bundesland="Niedersachsen",
        owner="sales1",
        cpv_codes=["19640000-4", "33760000"],
        positions=[
            {
                "pos_nr": "1.1",
                "short_text": "Müllsäcke 120L LDPE blau",
                "quantity": Decimal("250"),
                "unit": "Karton",
            },
            {
                "pos_nr": "1.2",
                "short_text": "Handtuchpapier Z-Falz",
                "quantity": Decimal("100"),
                "unit": "Stk",
            },
        ],
    )
    assert tender.source_format is TenderSourceFormat.MANUAL
    assert tender.tender_number.startswith("PRV-")
    assert tender.client_name == "Klinik Nord GmbH"
    assert tender.owner == "sales1"
    assert tender.metadata["source_portal"] == "PRIVATE_SECTOR"
    assert tender.metadata["bundesland"] == "Niedersachsen"
    assert tender.cpv_codes == ["19640000-4", "33760000"]
    assert len(tender.items) == 2
    assert tender.items[0].unit is UnitOfMeasure.KARTON
    assert tender.items[1].unit is UnitOfMeasure.STUECK


def test_create_manual_tender_and_assign_owner_api() -> None:
    settings = _settings()
    app = create_app(settings=settings, run_startup_checks=False)
    repo = _FakeTenderRepo()
    audit = _FakeAudit()
    users = _FakeUserRepo()
    app.dependency_overrides[get_session] = lambda: _FakeSession()
    app.dependency_overrides[get_tender_repository] = lambda: repo
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_user_repository] = lambda: users

    client = TestClient(app)
    with client:
        response = client.post(
            "/api/v1/tenders",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={
                "title": "Q1 Waste Bags Inquiry",
                "buyer_name": "OneEuro Partner Hotel GmbH",
                "description": "Direct B2B supply request",
                "source_portal": "PRIVATE_SECTOR",
                "bundesland": "Niedersachsen",
                "cpv_codes": ["19640000-4"],
                "owner_id": "sales1",
                "positions": [
                    {
                        "pos_nr": "1",
                        "short_text": "Müllsäcke 120L LDPE",
                        "quantity": "120",
                        "unit": "Karton",
                    }
                ],
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        tender_id = body["tender_id"]
        assert body["tender"]["source_format"] == "MANUAL"
        assert body["tender"]["owner"] == "sales1"
        assert body["tender"]["items"][0]["unit"] == "KARTON"
        assert audit.events[0]["event_type"] is AuditEventType.TENDER_INGESTED

        reassigned = client.patch(
            f"/api/v1/tenders/{tender_id}/owner",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={"owner": "admin"},
        )
        assert reassigned.status_code == 200, reassigned.text
        assert reassigned.json()["tender"]["owner"] == "admin"

        # Inactive owner is rejected with 422.
        inactive = client.post(
            "/api/v1/tenders",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={
                "title": "Bad Owner",
                "buyer_name": "Buyer",
                "owner_id": "inactive",
                "positions": [{"pos_nr": "1", "short_text": "Item", "quantity": "5", "unit": "STUECK"}],
            },
        )
        assert inactive.status_code == 422


def test_bootstrap_admin_owner_selection_is_accepted_for_manual_and_conversion() -> None:
    settings = _settings()
    app = create_app(settings=settings, run_startup_checks=False)
    repo = _FakeTenderRepo()
    audit = _FakeAudit()
    users = _FakeUserRepo()
    users.users.pop("admin")
    private_service = _FakePrivateService()
    app.dependency_overrides[get_session] = lambda: _FakeSession()
    app.dependency_overrides[get_tender_repository] = lambda: repo
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_user_repository] = lambda: users
    app.dependency_overrides[get_private_purchases_service] = lambda: private_service

    client = TestClient(app)
    with client:
        manual = client.post(
            "/api/v1/tenders",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={
                "title": "Bootstrap admin manual tender",
                "buyer_name": "Hotel Muster GmbH",
                "owner_id": "admin",
                "positions": [{"pos_nr": "1", "short_text": "Müllsäcke", "quantity": "10", "unit": "Karton"}],
            },
        )
        assert manual.status_code == 201, manual.text
        assert manual.json()["tender"]["owner"] == "admin"

        reassigned = client.patch(
            f"/api/v1/tenders/{manual.json()['tender_id']}/owner",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={"owner": "admin"},
        )
        assert reassigned.status_code == 200, reassigned.text
        assert reassigned.json()["tender"]["owner"] == "admin"

        converted = client.post(
            f"/api/v1/private-purchases/{private_service.opportunity_id}/convert-to-tender",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={"owner_id": "admin"},
        )
        assert converted.status_code == 201, converted.text
        assert converted.json()["tender"]["owner"] == "admin"
        assert private_service.calls[-1]["owner"] == "admin"


def test_explicit_unassigned_owner_sentinel_keeps_tender_unassigned() -> None:
    settings = _settings()
    app = create_app(settings=settings, run_startup_checks=False)
    repo = _FakeTenderRepo()
    audit = _FakeAudit()
    users = _FakeUserRepo()
    private_service = _FakePrivateService()
    app.dependency_overrides[get_session] = lambda: _FakeSession()
    app.dependency_overrides[get_tender_repository] = lambda: repo
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_user_repository] = lambda: users
    app.dependency_overrides[get_private_purchases_service] = lambda: private_service

    client = TestClient(app)
    with client:
        sentinel = client.post(
            "/api/v1/tenders",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={
                "title": "Unassigned sentinel",
                "buyer_name": "Buyer GmbH",
                "owner_id": "__unassigned__",
                "positions": [{"pos_nr": "1", "short_text": "Item", "quantity": "5", "unit": "STUECK"}],
            },
        )
        assert sentinel.status_code == 201, sentinel.text
        assert sentinel.json()["tender"]["owner"] is None

        explicit_null = client.post(
            "/api/v1/tenders",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={
                "title": "Explicit unassigned null",
                "buyer_name": "Buyer GmbH",
                "owner_id": None,
                "positions": [{"pos_nr": "1", "short_text": "Item", "quantity": "5", "unit": "STUECK"}],
            },
        )
        assert explicit_null.status_code == 201, explicit_null.text
        assert explicit_null.json()["tender"]["owner"] is None

        omitted = client.post(
            "/api/v1/tenders",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={
                "title": "Omitted owner",
                "buyer_name": "Buyer GmbH",
                "positions": [{"pos_nr": "1", "short_text": "Item", "quantity": "5", "unit": "STUECK"}],
            },
        )
        assert omitted.status_code == 201, omitted.text
        assert omitted.json()["tender"]["owner"] == "admin"

        converted = client.post(
            f"/api/v1/private-purchases/{private_service.opportunity_id}/convert-to-tender",
            headers=_auth_headers(settings, Role.ADMIN, "admin"),
            json={"owner_id": "Unassigned"},
        )
        assert converted.status_code == 201, converted.text
        assert converted.json()["tender"]["owner"] is None
        assert private_service.calls[-1]["owner"] is None


def test_convert_private_opportunity_to_tender_api() -> None:
    settings = _settings()
    app = create_app(settings=settings, run_startup_checks=False)
    private_service = _FakePrivateService()
    users = _FakeUserRepo()
    app.dependency_overrides[get_session] = lambda: _FakeSession()
    app.dependency_overrides[get_private_purchases_service] = lambda: private_service
    app.dependency_overrides[get_user_repository] = lambda: users

    client = TestClient(app)
    with client:
        response = client.post(
            f"/api/v1/private-purchases/{private_service.opportunity_id}/convert-to-tender",
            headers=_auth_headers(settings, Role.SALES, "sales1"),
            json={
                "title": "Hotel Muster Hygiene RFQ",
                "positions": [
                    {
                        "pos_nr": "1",
                        "short_text": "Toilettenpapier 3-lagig",
                        "quantity": "80",
                        "unit": "Karton",
                    }
                ],
            },
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        assert payload["created"] is True
        assert payload["opportunity"]["status"] == "promoted"
        assert payload["opportunity"]["linked_tender_id"] == payload["tender_id"]
        assert payload["tender"]["owner"] == "sales1"
        assert payload["tender"]["items"][0]["unit"] == "KARTON"

        missing = client.post(
            f"/api/v1/private-purchases/{uuid4()}/convert-to-tender",
            headers=_auth_headers(settings, Role.SALES, "sales1"),
        )
        assert missing.status_code == 404


async def test_upsert_supplier_quote_from_email_is_idempotent(monkeypatch: Any) -> None:
    settings = _settings()
    tender = build_manual_tender(
        title="Hygiene Tender",
        buyer_name="Stadt Wolfsburg",
        positions=[
            {
                "pos_nr": "1",
                "short_text": "Toilettenpapier 3-lagig",
                "quantity": Decimal("10"),
                "unit": "KARTON",
            }
        ],
    )
    supplier_id = uuid4()
    message = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        provider_thread_id="thread-1",
        direction=EmailDirection.INBOUND,
        from_email="sales@supplier.de",
        from_name="Supplier GmbH",
        subject=f"Re: RFQ {tender.tender_number}",
        matched_tender_id=tender.id,
        matched_supplier_id=supplier_id,
        supplier_quote_id=None,
        draft_offer_id=None,
        received_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    extracted = ExtractedSupplierQuote(
        line_items=[
            ExtractedQuoteLine(
                position_number="1",
                description="Toilettenpapier 3-lagig",
                quantity="10",
                unit="Karton",
                unit_price_net="25.60",
                total_net="256.00",
                minimum_order_quantity="5 Kartons",
                lead_time_text="5-7 Werktage",
                source="PDF attachment: angebot.pdf",
            )
        ],
        quote_reference="Q-4711",
        total_amount_net="256.00",
        lead_time_days=7,
        lead_time_text="5-7 Werktage",
        minimum_order_quantity="5 Kartons",
        payment_terms="14 Tage netto",
        quotation_validity="14.12.2026",
        currency="EUR",
        confidence=0.92,
        source_evidence=["PDF attachment: angebot.pdf: Pos 1 25,60 EUR"],
    )

    saved_quotes: dict[UUID, SupplierQuote] = {}

    class _StubTenderRepo:
        def __init__(self, _session: Any) -> None:
            pass

        async def get(self, tender_id: UUID) -> StoredTender | None:
            return StoredTender(tender=tender) if tender_id == tender.id else None

    class _StubSupplierQuoteRepo:
        def __init__(self, _session: Any) -> None:
            pass

        async def upsert_from_email(
            self,
            quote: SupplierQuote,
            *,
            existing_quote_id: UUID | None = None,
            email_message_id: str | None = None,
        ) -> Any:
            del email_message_id
            if existing_quote_id is not None and existing_quote_id in saved_quotes:
                saved_quotes[existing_quote_id] = quote.model_copy(update={"id": existing_quote_id})
                return SimpleNamespace(quote_id=existing_quote_id, created=False, updated=True)
            saved_quotes[quote.id] = quote
            return SimpleNamespace(quote_id=quote.id, created=True, updated=True)

    class _StubSession:
        def __init__(self) -> None:
            self.committed = 0

        async def get(self, _model: Any, _pk: Any) -> Any:
            return SimpleNamespace(name="Supplier GmbH")

        async def commit(self) -> None:
            self.committed += 1

    monkeypatch.setattr("src.services.email_quote_drafts.TenderRepository", _StubTenderRepo)
    monkeypatch.setattr("src.services.email_quote_drafts.SupplierQuoteRepository", _StubSupplierQuoteRepo)

    session = _StubSession()
    audit = _FakeAudit()

    first_id, first_created = await upsert_supplier_quote_from_email(
        session,  # type: ignore[arg-type]
        message=message,  # type: ignore[arg-type]
        quote=extracted,
        settings=settings,
        actor="admin",
        audit=audit,  # type: ignore[arg-type]
    )
    assert first_id is not None
    assert first_created is True
    assert message.supplier_quote_id == first_id
    assert message.draft_offer_id is None
    assert len(saved_quotes) == 1

    stored = saved_quotes[first_id]
    assert stored.status is SupplierQuoteStatus.RECEIVED
    assert stored.currency is Currency.EUR
    assert stored.quote_reference == "Q-4711"
    assert stored.valid_until == date(2026, 12, 14)
    assert stored.delivery_days == 7
    assert stored.total_net == Decimal("256.00")
    assert stored.raw_extraction["source"] == "email"
    assert stored.lines[0].tender_item_id == tender.items[0].id
    assert stored.lines[0].unit is UnitOfMeasure.KARTON
    assert stored.lines[0].unit_price_net == Decimal("25.6000")
    assert stored.lines[0].moq == Decimal("5")

    # Re-parsing the same email with an updated price updates the existing SupplierQuote in place.
    updated_extracted = extracted.model_copy(
        update={
            "line_items": [
                extracted.line_items[0].model_copy(update={"unit_price_net": "24.00", "total_net": "240.00"})
            ],
            "total_amount_net": "240.00",
        }
    )
    second_id, second_created = await upsert_supplier_quote_from_email(
        session,  # type: ignore[arg-type]
        message=message,  # type: ignore[arg-type]
        quote=updated_extracted,
        settings=settings,
        actor="admin",
        audit=audit,  # type: ignore[arg-type]
    )
    assert second_id == first_id
    assert second_created is False
    assert len(saved_quotes) == 1
    assert saved_quotes[first_id].total_net == Decimal("240.00")
    assert saved_quotes[first_id].lines[0].unit_price_net == Decimal("24.0000")
    assert audit.events[-1]["event_type"] is AuditEventType.SUPPLIER_QUOTE_INGESTED
    assert audit.events[-1]["payload"]["action"] == "updated"
