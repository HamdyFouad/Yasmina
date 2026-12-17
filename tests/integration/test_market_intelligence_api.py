"""API tests for the Market Winners endpoints."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.deps import get_email_account_service, get_market_intelligence_service
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app

JWT_SECRET = "market-intelligence-api-secret-32-bytes"
SETTINGS = Settings(
    _env_file=None,
    database_url=None,
    jwt_secret_key=JWT_SECRET,
    api_admin_password="test-admin-password",
    company_name="OneEuro",
    company_city="Wolfsburg",
    company_street="Wohltbergstr. 21",
    company_postal_code="38440",
    company_email="sales@oneeuro.net",
    company_phone="+49 177 1815223",
)
AWARD_ID = uuid4()


def token(role: Role, subject: str = "user") -> str:
    return create_access_token(SETTINGS, subject, [role])


ADMIN = {"Authorization": f"Bearer {token(Role.ADMIN, 'admin-user')}"}
SALES = {"Authorization": f"Bearer {token(Role.SALES, 'sales-a')}"}
VIEWER = {"Authorization": f"Bearer {token(Role.VIEWER, 'viewer')}"}


class FakeRepository:
    def __init__(self) -> None:
        self.awards: dict[Any, Any] = {
            AWARD_ID: SimpleNamespace(
                id=AWARD_ID,
                outreach_draft_json={"language": "de_en"},
            )
        }

    async def get(self, award_id: Any) -> Any:
        return self.awards.get(award_id)

    async def distinct_years(self) -> list[int]:
        return [2026, 2025, 2024]


class FakeMarketService:
    def __init__(self) -> None:
        self.repository = FakeRepository()
        self.calls: list[tuple[str, Any]] = []
        self.winners_result = {
            "winners": [
                {
                    "winner_name": "Alpha GmbH",
                    "wins_count": 2,
                    "win_share_count_pct": 66.7,
                    "total_awarded_value_net": "260000.00",
                    "estimated_size_tier": "medium",
                }
            ],
            "count": 1,
            "limit": 50,
            "offset": 0,
            "sort_by": "wins_count",
            "sort_dir": "desc",
        }

    async def winners(self, filters: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("winners", (filters, kwargs)))
        return self.winners_result

    async def awards(self, filters: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("awards", (filters, kwargs)))
        return {"awards": [], "count": 0, "limit": 50, "offset": 0}

    async def analytics(self, filters: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("analytics", (filters, kwargs)))
        return {
            "summary": {
                "total_awarded_tenders": 2,
                "unique_winners": 1,
                "total_awarded_value_net": "260000.00",
                "top_winner": self.winners_result["winners"][0],
            },
            "bundesland_distribution": [],
            "size_distribution": [],
            "filters": {},
        }

    async def sync(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("sync", kwargs))
        return {
            "years": [2022, 2023, 2024, 2025, 2026],
            "fetched": 0,
            "inserted": 0,
            "updated": 0,
            "errors": [],
        }

    async def promote(self, award_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("promote", (award_id, kwargs)))
        return {
            "supplier": {"id": str(uuid4()), "name": "Alpha GmbH", "relationship_type": "supplier"},
            "linked_awards": 2,
            "created": True,
        }

    async def draft_outreach(self, award_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("draft", (award_id, kwargs)))
        return {
            "recipient_email": "info@alpha.example",
            "subject": "Herzlichen Glückwunsch",
            "body": "Sehr geehrte Damen und Herren",
            "language": kwargs["language"],
            "status": "draft",
        }

    async def save_draft(self, award_id: Any, draft: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("save", (award_id, draft, kwargs)))
        return {**draft, "status": kwargs.get("status", "pending_review")}

    async def mark_sent(self, award_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("sent", (award_id, kwargs)))
        return {"status": "sent"}


class FakeEmailAccounts:
    def __init__(self, active: bool = True) -> None:
        self.active = active
        self.sent: list[dict[str, Any]] = []
        self.drafts: list[dict[str, Any]] = []
        self.accounts = self

    async def get_default_active(self) -> Any:
        if not self.active:
            return None
        return SimpleNamespace(id=uuid4(), email_address="sales@oneeuro.net")

    async def save_draft_to_zoho(self, **kwargs: Any) -> dict[str, Any]:
        self.drafts.append(kwargs)
        return {"account_id": "acc"}

    async def send_message(self, account_id: Any, **kwargs: Any) -> Any:
        self.sent.append(kwargs)
        return SimpleNamespace(as_dict=lambda: {"subject": kwargs["subject"], "id": "msg-1"})


@pytest.fixture()
def api() -> Any:
    app = create_app(SETTINGS, run_startup_checks=False)
    service = FakeMarketService()
    email = FakeEmailAccounts()
    app.dependency_overrides[get_market_intelligence_service] = lambda: service
    app.dependency_overrides[get_email_account_service] = lambda: email
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, service=service, email=email)


def test_years_and_winners_forward_filters_and_sorting(api: Any) -> None:
    years = api.client.get("/api/v1/market-intelligence/years", headers=VIEWER)
    assert years.status_code == 200
    assert years.json()["years"] == [2026, 2025, 2024]

    response = api.client.get(
        "/api/v1/market-intelligence/winners",
        headers=VIEWER,
        params={
            "year": 2025,
            "bundesland": "Bayern",
            "size_tier": "medium",
            "search": "alpha",
            "sort_by": "winner_name",
            "sort_dir": "asc",
            "limit": 10,
            "offset": 5,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["winners"][0]["winner_name"] == "Alpha GmbH"
    filters, kwargs = api.service.calls[-1][1]
    assert filters.year == 2025
    assert filters.bundesland == "Bayern"
    assert filters.search == "alpha"
    assert kwargs["size_tier"] == "medium"
    assert kwargs["sort_by"] == "winner_name"


def test_market_cpv_filters_forward_prefixes_to_all_views(api: Any) -> None:
    by_category = api.client.get(
        "/api/v1/market-intelligence/winners",
        headers=VIEWER,
        params={"cpv_categories": "ppe_safety"},
    )
    assert by_category.status_code == 200, by_category.text
    filters, _ = api.service.calls[-1][1]
    assert filters.cpv_prefixes == ("18143000", "18113000", "18141000")

    by_code = api.client.get(
        "/api/v1/market-intelligence/awards",
        headers=VIEWER,
        params={"cpv_codes": "19640000-4"},
    )
    assert by_code.status_code == 200, by_code.text
    filters, _ = api.service.calls[-1][1]
    assert filters.cpv_prefixes == ("19640000",)

    analytics = api.client.get(
        "/api/v1/market-intelligence/analytics",
        headers=VIEWER,
        params={"cpv_categories": "films_packaging", "cpv_codes": "18143000-3"},
    )
    assert analytics.status_code == 200, analytics.text
    filters, _ = api.service.calls[-1][1]
    assert "19521000" in filters.cpv_prefixes
    assert "18143000" in filters.cpv_prefixes

    select_all = api.client.get(
        "/api/v1/market-intelligence/analytics",
        headers=VIEWER,
        params={"select_all": "true"},
    )
    assert select_all.status_code == 200, select_all.text
    filters, _ = api.service.calls[-1][1]
    assert filters.cpv_prefixes is None

    none = api.client.get(
        "/api/v1/market-intelligence/winners",
        headers=VIEWER,
        params={"select_all": "false"},
    )
    assert none.status_code == 200, none.text
    filters, _ = api.service.calls[-1][1]
    assert filters.cpv_prefixes == ()

    invalid = api.client.get(
        "/api/v1/market-intelligence/awards",
        headers=VIEWER,
        params={"cpv_categories": "not_a_category"},
    )
    assert invalid.status_code == 422, invalid.text


def test_awards_and_analytics_endpoints(api: Any) -> None:
    awards = api.client.get(
        "/api/v1/market-intelligence/awards",
        headers=VIEWER,
        params={"year": 2024, "sort_by": "awarded_value_net", "sort_dir": "asc"},
    )
    assert awards.status_code == 200, awards.text
    filters, kwargs = api.service.calls[-1][1]
    assert filters.year == 2024
    assert kwargs["sort_by"] == "awarded_value_net"

    analytics = api.client.get(
        "/api/v1/market-intelligence/analytics",
        headers=VIEWER,
        params={"bundesland": "Bayern", "size_tier": "large"},
    )
    assert analytics.status_code == 200, analytics.text
    assert analytics.json()["summary"]["top_winner"]["winner_name"] == "Alpha GmbH"
    filters, kwargs = api.service.calls[-1][1]
    assert filters.bundesland == "Bayern"
    assert kwargs["size_tier"] == "large"


def test_sync_default_window_and_year_backfill(api: Any) -> None:
    default = api.client.post("/api/v1/market-intelligence/sync", headers=ADMIN, json={})
    assert default.status_code == 200, default.text
    assert api.service.calls[-1][1]["year"] is None

    backfill = api.client.post(
        "/api/v1/market-intelligence/sync",
        headers=SALES,
        json={"year": 2021, "keyword": "reinigung"},
    )
    assert backfill.status_code == 200, backfill.text
    assert api.service.calls[-1][1]["year"] == 2021
    assert api.service.calls[-1][1]["keyword"] == "reinigung"

    selected = api.client.post(
        "/api/v1/market-intelligence/sync",
        headers=SALES,
        json={"year": 2021, "cpv_categories": ["ppe_safety"]},
    )
    assert selected.status_code == 200, selected.text
    assert api.service.calls[-1][1]["cpv_categories"] == ["ppe_safety"]

    denied = api.client.post("/api/v1/market-intelligence/sync", headers=VIEWER, json={})
    assert denied.status_code == 403


def test_sync_value_error_returns_422(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing_sync(**kwargs: Any) -> dict[str, Any]:
        raise ValueError("year must be between 2000 and 2100")

    monkeypatch.setattr(api.service, "sync", failing_sync)
    response = api.client.post("/api/v1/market-intelligence/sync", headers=ADMIN, json={})

    assert response.status_code == 422, response.text
    assert "year must be between" in response.json()["detail"]


def test_promote_winner_to_supplier(api: Any) -> None:
    response = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/promote-supplier",
        headers=ADMIN,
        json={"relationship_type": "subcontracting_partner"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["supplier"]["relationship_type"] == "supplier"
    award_id, kwargs = api.service.calls[-1][1]
    assert award_id == AWARD_ID
    assert kwargs["relationship_type"] == "subcontracting_partner"

    denied = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/promote-supplier",
        headers=SALES,
        json={},
    )
    assert denied.status_code == 403


def test_generate_save_and_send_outreach_drafts(api: Any) -> None:
    generated = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach",
        headers=SALES,
        json={"language": "de_en"},
    )
    assert generated.status_code == 200, generated.text
    assert generated.json()["language"] == "de_en"
    assert generated.json()["zoho_saved"] is False
    _award_id, draft_kwargs = api.service.calls[-1][1]
    assert draft_kwargs["language"] == "de_en"

    zoho = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach",
        headers=ADMIN,
        json={"language": "de", "save_to_zoho": True},
    )
    assert zoho.status_code == 200, zoho.text
    assert zoho.json()["zoho_saved"] is True
    assert api.email.drafts

    saved = api.client.put(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach",
        headers=SALES,
        json={
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "language": "de",
            "status": "pending_review",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["status"] == "pending_review"

    unconfirmed = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach/send",
        headers=SALES,
        json={
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "confirm": False,
        },
    )
    assert unconfirmed.status_code == 422

    sent = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach/send",
        headers=SALES,
        json={
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "confirm": True,
        },
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"
    assert api.email.sent[0]["to_emails"] == ("kontakt@alpha.example",)


def test_send_without_connected_mailbox_is_rejected(api: Any) -> None:
    api.email.active = False
    response = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach/send",
        headers=SALES,
        json={
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "confirm": True,
        },
    )
    assert response.status_code == 409


def test_send_outreach_missing_award_returns_404_before_email_and_preserves_language(
    api: Any,
) -> None:
    sent = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach/send",
        headers=SALES,
        json={
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "confirm": True,
        },
    )
    assert sent.status_code == 200, sent.text
    save_call = next(call for call in reversed(api.service.calls) if call[0] == "save")
    assert save_call[1][1]["language"] == "de_en"
    assert len(api.email.sent) == 1

    api.service.repository.awards.clear()
    missing = api.client.post(
        f"/api/v1/market-intelligence/{AWARD_ID}/draft-outreach/send",
        headers=SALES,
        json={
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "language": "de",
            "confirm": True,
        },
    )
    assert missing.status_code == 404
    assert len(api.email.sent) == 1
