"""API tests for full-dataset export endpoints."""

from __future__ import annotations

from datetime import UTC, date, datetime
from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from src.api.deps import (
    get_audit_service,
    get_customer_repository,
    get_market_intelligence_service,
    get_supplier_repository,
    get_tender_repository,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.repositories.tender_repository import StoredTender

JWT_SECRET = "export-api-secret-with-at-least-32-bytes"
SETTINGS = Settings(
    _env_file=None,
    database_url=None,
    jwt_secret_key=JWT_SECRET,
    api_admin_password="test-admin-password",
)
ADMIN = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'admin-export', [Role.ADMIN])}"}


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def winner_row(index: int) -> dict[str, Any]:
    return {
        "winner_name": '=HYPERLINK("https://evil.example")' if index == 0 else f"Winner {index}",
        "estimated_size_tier": "large",
        "wins_count": 5,
        "win_share_count_pct": 12.5,
        "total_awarded_value_net": "125000.50",
        "bundesland_breakdown": [{"bundesland": "Bayern", "count": 5}],
        "yearly_breakdown": [{"year": 2026, "wins_count": 5}],
        "winner_email": "winner@example.de",
        "winner_phone": "+49 1",
        "winner_website": "https://winner.example",
        "winner_street": "Musterweg 1",
        "winner_postal_code": "80331",
        "winner_city": "München",
        "winner_bundesland": "Bayern",
        "winner_country": "DE",
        "linked_supplier_id": None,
    }


def award_row(index: int) -> dict[str, Any]:
    return {
        "source_notice_id": f"{index}-2026",
        "tender_reference": f"TEN-{index}",
        "title": "Rahmenvertrag Reinigung",
        "winner_name": f"Winner {index}",
        "winner_bundesland": "Bayern",
        "contracting_authority": "Stadt München",
        "award_date": "2026-03-12",
        "award_year": 2026,
        "awarded_value_net": "1000.00",
        "cpv_codes": ["90910000"],
        "notice_url": f"https://ted.europa.eu/de/notice/-/detail/{index}-2026",
    }


class FakeMarketService:
    def __init__(self) -> None:
        self.audit = FakeAudit()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def winners(self, filters: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("winners", kwargs))
        rows = [winner_row(index) for index in range(250)]
        return {"winners": rows, "count": len(rows), "limit": 1_000_000, "offset": 0}

    async def awards(self, filters: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("awards", kwargs))
        rows = [award_row(index) for index in range(260)]
        return {"awards": rows, "count": len(rows), "limit": 1_000_000, "offset": 0}


def supplier_row(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        name="=2+2" if index == 0 else f"Supplier {index}",
        relationship_type="subcontracting_partner",
        product_categories=["tissue", "hygiene"],
        street="Gewerbepark 7",
        postal_code="93055",
        city="Regensburg",
        country_code="DE",
        email="supplier@example.de",
        phone="+49 941 123",
        website="https://supplier.example",
        notes="Preferred supplier",
        is_active=True,
    )


def customer_row(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        name=f"Customer {index}",
        legal_name="Customer GmbH",
        street="Rathausplatz 1",
        postal_code="93047",
        city="Regensburg",
        country_code="DE",
        contact_email="buyer@example.de",
        phone="+49 941 456",
        vat_id="DE123456789",
        leitweg_id="991-03730-19",
        notes="Municipal buyer",
        is_active=index % 2 == 0,
    )


class FakeSupplierRepository:
    def __init__(self) -> None:
        self.rows = [supplier_row(index) for index in range(250)]
        self.kwargs: dict[str, Any] = {}

    async def list_suppliers(self, **kwargs: Any) -> list[SimpleNamespace]:
        self.kwargs = kwargs
        return self.rows


class FakeCustomerRepository:
    def __init__(self) -> None:
        self.rows = [customer_row(index) for index in range(250)]
        self.kwargs: dict[str, Any] = {}

    async def list_customers(self, **kwargs: Any) -> list[SimpleNamespace]:
        self.kwargs = kwargs
        return self.rows


def tender_row(index: int) -> StoredTender:
    tender = SimpleNamespace(
        tender_number=f"TED-{index}-2026",
        title="Rahmenvertrag Gebäudereinigung",
        status="SUBMITTED",
        client_name="Stadt München",
        source_format="PORTAL",
        source_reference="https://portal.example/tender",
        documents_url="https://portal.example/documents",
        publication_date=date(2026, 1, 2),
        submission_deadline=datetime(2026, 2, 3, 10, 0, tzinfo=UTC),
        cpv_codes=["90911200"],
        metadata={"estimated_value": "125000.50"},
    )
    qualification = SimpleNamespace(fit_score=8, verdict="recommended")
    return StoredTender(tender=tender, qualification=qualification, documents=(object(),))


class FakeTenderRepository:
    def __init__(self) -> None:
        self.rows = [tender_row(index) for index in range(250)]
        self.kwargs: dict[str, Any] = {}

    async def list_tenders(self, **kwargs: Any) -> list[StoredTender]:
        self.kwargs = kwargs
        return self.rows


@pytest.fixture()
def api() -> Any:
    app = create_app(SETTINGS, run_startup_checks=False)
    market = FakeMarketService()
    suppliers = FakeSupplierRepository()
    customers = FakeCustomerRepository()
    tenders = FakeTenderRepository()
    audit = FakeAudit()
    app.dependency_overrides[get_market_intelligence_service] = lambda: market
    app.dependency_overrides[get_supplier_repository] = lambda: suppliers
    app.dependency_overrides[get_customer_repository] = lambda: customers
    app.dependency_overrides[get_tender_repository] = lambda: tenders
    app.dependency_overrides[get_audit_service] = lambda: audit
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            market=market,
            suppliers=suppliers,
            customers=customers,
            tenders=tenders,
            audit=audit,
        )


def assert_xlsx(response: Any, *, sheets: list[str], filename_prefix: str) -> Any:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith(f'attachment; filename="{filename_prefix}-')
    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == sheets
    return workbook


def assert_pdf(response: Any) -> None:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content.startswith(b"%PDF-")
    assert len(response.content) > 1000


def test_market_export_contains_all_winners_and_awards(api: Any) -> None:
    response = api.client.get(
        "/api/v1/market-intelligence/export",
        headers=ADMIN,
        params={"format": "xlsx", "scope": "winners", "year": 2026},
    )
    workbook = assert_xlsx(
        response,
        sheets=["Winners Summary", "All Awarded Contracts"],
        filename_prefix="yasmina-market-winners",
    )
    winners = workbook["Winners Summary"]
    contracts = workbook["All Awarded Contracts"]
    assert winners.max_row - 6 == 250
    assert contracts.max_row - 6 == 260
    assert winners["A7"].value == '\'=HYPERLINK("https://evil.example")'
    assert winners["E7"].value == 125000.50
    assert all(call[1]["limit"] == 1_000_000 for call in api.market.calls)

    pdf = api.client.get(
        "/api/v1/market-intelligence/export",
        headers=ADMIN,
        params={"format": "pdf", "scope": "awards", "bundesland": "Bayern"},
    )
    assert_pdf(pdf)
    assert api.market.audit.entries[-1]["event_type"].value == "SYSTEM_EXPORT_GENERATED"


def test_supplier_export_contains_all_rows(api: Any) -> None:
    response = api.client.get(
        "/api/v1/suppliers/export",
        headers=ADMIN,
        params={"format": "xlsx", "active": "true"},
    )
    workbook = assert_xlsx(response, sheets=["Suppliers"], filename_prefix="yasmina-suppliers")
    sheet = workbook["Suppliers"]
    assert sheet.max_row - 6 == 250
    assert sheet["A7"].value == "'=2+2"
    assert api.suppliers.kwargs["limit"] == 1_000_000
    assert_pdf(
        api.client.get(
            "/api/v1/suppliers/export",
            headers=ADMIN,
            params={"format": "pdf"},
        )
    )


def test_customer_export_contains_all_rows(api: Any) -> None:
    response = api.client.get(
        "/api/v1/customers/export",
        headers=ADMIN,
        params={"format": "xlsx"},
    )
    workbook = assert_xlsx(response, sheets=["Customers"], filename_prefix="yasmina-customers")
    sheet = workbook["Customers"]
    assert sheet.max_row - 6 == 250
    assert sheet["J7"].value == "DE123456789"
    assert api.customers.kwargs["limit"] == 1_000_000
    assert_pdf(
        api.client.get(
            "/api/v1/customers/export",
            headers=ADMIN,
            params={"format": "pdf"},
        )
    )


def test_tender_export_contains_all_rows(api: Any) -> None:
    response = api.client.get(
        "/api/v1/tenders/export",
        headers=ADMIN,
        params={"format": "xlsx", "status": "PUBLISHED"},
    )
    workbook = assert_xlsx(response, sheets=["Tenders"], filename_prefix="yasmina-tenders")
    sheet = workbook["Tenders"]
    assert sheet.max_row - 6 == 250
    assert sheet["D7"].value == 8
    assert sheet["K7"].value == 125000.50
    assert api.tenders.kwargs["limit"] == 1_000_000
    assert_pdf(
        api.client.get(
            "/api/v1/tenders/export",
            headers=ADMIN,
            params={"format": "pdf"},
        )
    )
    assert len(api.audit.entries) == 2
