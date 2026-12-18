"""API tests for the Private Purchases module."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from src.api.deps import (
    get_audit_service,
    get_email_account_service,
    get_private_purchases_service,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.models.enums import (
    PrivateCompanyType,
    PrivateFitVerdict,
    PrivateOpportunityStatus,
    PrivateRecordType,
)

SETTINGS = Settings(
    _env_file=None,
    database_url=None,
    app_env="test",
    jwt_secret_key="private-purchases-jwt-secret-32-bytes",
    api_admin_password="test-admin-password",
    company_name="OneEuro",
    company_city="Wolfsburg",
    company_street="Wohlbergstr. 21",
    company_postal_code="38440",
    company_email="sales@oneeuro.net",
    company_phone="+49 177 1815223",
)
ADMIN = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'admin', [Role.ADMIN])}"}
SALES = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'sales', [Role.SALES])}"}
VIEWER = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'viewer', [Role.VIEWER])}"}
SOURCE_ID = "55555555-5555-4555-8555-555555555555"


def source_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": SOURCE_ID,
        "name": "Buyer Portal GmbH",
        "url": "https://buyer-portal.example/",
        "source_domain": "buyer-portal.example",
        "record_type": "corporate_buyer_portal",
        "cpv_categories": ["waste_bags"],
        "cpv_codes": ["19640000-4"],
        "bundesland": "Bayern",
        "notes": "RFQ portal",
        "enabled": True,
        "status": "new",
        "last_error": None,
        "last_fetched_at": None,
        "fetched_count": 0,
        "inserted_count": 0,
        "updated_count": 0,
        "opportunity_count": 0,
        "created_at": "2026-03-01T09:00:00Z",
        "updated_at": "2026-03-01T09:00:00Z",
    }
    payload.update(overrides)
    return payload


def opportunity_row() -> SimpleNamespace:
    now = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    return SimpleNamespace(
        id=uuid4(),
        record_type=PrivateRecordType.PRIVATE_RFP,
        source_domain="example-buyer.de",
        source_url="https://example-buyer.de/einkauf/hygiene",
        source_label="example-buyer.de",
        company_name="Klinik Beispiel GmbH",
        company_type=PrivateCompanyType.HOSPITALITY_HEALTHCARE,
        title="Hygieneartikel für Klinik",
        description="Ausschreibung für Hygieneartikel",
        street="Musterstraße 12",
        postal_code="80331",
        city="München",
        bundesland="Bayern",
        country="DE",
        contact_email="einkauf@example-buyer.de",
        contact_phone="+49 89 123456",
        website="https://example-buyer.de",
        portal_registration_url="https://example-buyer.de/lieferantenportal",
        cpv_categories=["waste_bags"],
        cpv_codes=["19640000"],
        matched_keywords=["müllsäcke"],
        deadline_date=None,
        estimated_volume_net=None,
        currency="EUR",
        status=PrivateOpportunityStatus.NEW,
        qualification_score=8,
        fit_verdict=PrivateFitVerdict.PURSUE,
        fit_reasons=[
            {
                "code": "cpv_category_match",
                "label": "Core CPV category match",
                "detail": "The lead covers waste and refuse bags.",
            }
        ],
        risk_flags=[],
        qualification_summary="Worth pursuing (8/10): core CPV category match.",
        qualified_at=now,
        qualification_profile_version=1,
        linked_supplier_id=None,
        linked_customer_id=None,
        linked_tender_id=None,
        outreach_draft_json=None,
        raw_metadata={"query": "test"},
        discovered_at=now,
        created_at=now,
        updated_at=now,
    )


class FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.row = opportunity_row()

    async def list_opportunities(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("list", kwargs))
        from src.services.private_procurement import private_opportunity_payload

        return {
            "opportunities": [private_opportunity_payload(self.row)],
            "count": 1,
            "limit": kwargs["limit"],
            "offset": kwargs["offset"],
            "stats": {
                "total": 1,
                "private_rfp": 1,
                "corporate_buyer_portal": 0,
                "private_supplier": 0,
                "buyer_portals": 1,
                "pursue": 1,
                "review": 0,
                "skip": 0,
                "unqualified": 0,
                "average_score": 8.0,
                "top_bundeslaender": [{"bundesland": "Bayern", "count": 1}],
            },
        }

    def build_filter(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(("filter", kwargs))
        return SimpleNamespace(**kwargs)

    async def all(self, filters: Any) -> list[SimpleNamespace]:
        self.calls.append(("all", filters))
        return [self.row]

    async def discover(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("discover", kwargs))
        return {
            "queries": ["query"],
            "results": 2,
            "stored": 1,
            "inserted": 1,
            "updated": 0,
            "skipped": 1,
            "errors": [],
        }

    async def get(self, opportunity_id: Any) -> SimpleNamespace | None:
        self.calls.append(("get", opportunity_id))
        return self.row if opportunity_id == self.row.id else None

    async def qualify_opportunity(
        self,
        opportunity_id: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls.append(("qualify", (opportunity_id, kwargs)))
        if opportunity_id != self.row.id:
            raise LookupError("private opportunity not found")
        self.row.qualification_score = 9
        self.row.fit_verdict = PrivateFitVerdict.PURSUE
        from src.services.private_procurement import private_opportunity_payload

        return private_opportunity_payload(self.row)

    async def qualify_batch(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("qualify_batch", kwargs))
        return {
            "evaluated": 2,
            "skipped": 1,
            "errors": [],
            "pursue": 1,
            "review": 1,
            "skip": 0,
            "profile_version": 2,
        }

    async def import_csv(self, data: bytes, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("import", (data, kwargs)))
        if b"MISSING_HEADER" in data:
            from src.services.private_purchase_import import PrivateImportError

            raise PrivateImportError("missing required column(s): record_type")
        if b"NO_VALID_ROWS" in data:
            raise ValueError("no valid rows in leads.csv: Row 2: company_name is required")
        return {
            "filename": kwargs["filename"],
            "rows": 2,
            "stored": 1,
            "imported": 1,
            "updated": 0,
            "skipped": 1,
            "errors": ["Row 3: duplicate source_url https://example.test/ (already imported from row 2)"],
            "record_types": {"corporate_buyer_portal": 1},
            "cpv_categories": ["waste_bags"],
        }

    async def list_sources(self) -> dict[str, Any]:
        self.calls.append(("list_sources", None))
        return {"sources": [source_payload()], "count": 1, "enabled": 1}

    async def add_source(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("add_source", kwargs))
        url = str(kwargs["url"])
        if "127.0.0.1" in url or "bund.de" in url:
            raise ValueError("source URL must point at a public internet host")
        if "duplicate" in url:
            raise ValueError(f"a private source for {url} already exists")
        return source_payload(
            url=url,
            record_type=str(kwargs["record_type"]),
            name=kwargs["name"] or "buyer-portal.example",
            cpv_categories=list(kwargs["cpv_categories"] or []),
            cpv_codes=list(kwargs["cpv_codes"] or []),
            bundesland=kwargs["bundesland"],
            notes=kwargs["notes"],
        )

    async def set_source_enabled(
        self,
        source_id: Any,
        enabled: bool,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls.append(("set_source_enabled", (source_id, enabled, kwargs)))
        if str(source_id) != SOURCE_ID:
            raise LookupError("private source not found")
        return source_payload(enabled=enabled)

    async def delete_source(self, source_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("delete_source", (source_id, kwargs)))
        if str(source_id) != SOURCE_ID:
            raise LookupError("private source not found")
        return {"deleted": True, "source_id": str(source_id)}

    async def fetch_sources(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("fetch_sources", kwargs))
        return {
            "sources": [
                {
                    "source_id": SOURCE_ID,
                    "name": "Buyer Portal GmbH",
                    "url": "https://buyer-portal.example/",
                    "status": "ok",
                    "fetched": 2,
                    "inserted": 1,
                    "updated": 1,
                    "errors": [],
                }
            ],
            "count": 1,
            "fetched": 2,
            "inserted": 1,
            "updated": 1,
            "skipped": 0,
            "errors": [],
        }

    async def promote_customer(self, opportunity_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("promote_customer", (opportunity_id, kwargs)))
        return {
            "customer": {
                "id": str(uuid4()),
                "name": self.row.company_name,
                "city": self.row.city,
            },
            "created": True,
        }

    async def promote_supplier(self, opportunity_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("promote_supplier", (opportunity_id, kwargs)))
        return {
            "supplier": {
                "id": str(uuid4()),
                "name": self.row.company_name,
                "relationship_type": "supplier",
            },
            "created": True,
        }

    async def draft_outreach(self, opportunity_id: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("draft", (opportunity_id, kwargs)))
        return {
            "recipient_email": self.row.contact_email,
            "recipient_name": self.row.company_name,
            "subject": "Angebot / Supply offer",
            "body": "Sehr geehrte Damen und Herren",
            "language": kwargs["language"],
            "status": "draft",
        }

    async def save_draft(self, opportunity_id: Any, draft: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("save_draft", (opportunity_id, draft, kwargs)))
        return {**draft, "status": kwargs["status"]}

    async def change_status(self, opportunity_id: Any, status: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("status", (opportunity_id, status, kwargs)))
        self.row.status = PrivateOpportunityStatus(status)
        from src.services.private_procurement import private_opportunity_payload

        return private_opportunity_payload(self.row)


class FakeEmail:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def save_draft_to_zoho(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def make_client() -> tuple[TestClient, FakeService, FakeEmail, FakeAudit]:
    app = create_app(SETTINGS, run_startup_checks=False)
    service = FakeService()
    email = FakeEmail()
    audit = FakeAudit()
    app.dependency_overrides[get_private_purchases_service] = lambda: service
    app.dependency_overrides[get_email_account_service] = lambda: email
    app.dependency_overrides[get_audit_service] = lambda: audit
    return TestClient(app), service, email, audit


def test_private_purchases_list_filters_and_roles() -> None:
    client, service, _, _ = make_client()
    with client:
        response = client.get(
            "/api/v1/private-purchases",
            params={
                "record_type": "buyer",
                "bundesland": "Bayern",
                "status": "new",
                "search": "hygiene",
                "cpv_categories": "waste_bags",
                "select_all": "false",
                "limit": 5,
                "offset": 10,
                "sort_by": "qualification_score",
                "fit_verdict": "pursue",
                "min_score": 7,
                "max_score": 10,
            },
            headers=SALES,
        )
        viewer = client.get("/api/v1/private-purchases", headers=VIEWER)
        anonymous = client.get("/api/v1/private-purchases")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert body["opportunities"][0]["record_type"] == "private_rfp"
    assert body["stats"]["top_bundeslaender"][0]["bundesland"] == "Bayern"
    assert body["filters"]["record_type"] == "buyer"
    assert body["filters"]["CPV categories"] == "waste_bags"
    list_call = next(call for call in service.calls if call[0] == "list")
    assert list_call[1]["record_type"] == "buyer"
    assert list_call[1]["bundesland"] == "Bayern"
    assert list_call[1]["limit"] == 5
    assert list_call[1]["offset"] == 10
    assert list_call[1]["cpv_categories"] == ["waste_bags"]
    assert list_call[1]["fit_verdict"] == "pursue"
    assert list_call[1]["min_score"] == 7
    assert list_call[1]["max_score"] == 10
    assert viewer.status_code == 200
    assert anonymous.status_code == 401


def test_private_qualification_single_and_batch_endpoints() -> None:
    client, service, _, _ = make_client()
    row = service.row
    with client:
        single = client.post(
            f"/api/v1/private-purchases/{row.id}/qualify",
            params={"force": "true"},
            headers=SALES,
        )
        missing = client.post(
            f"/api/v1/private-purchases/{uuid4()}/qualify",
            headers=SALES,
        )
        viewer = client.post(
            f"/api/v1/private-purchases/{row.id}/qualify",
            headers=VIEWER,
        )
        batch = client.post(
            "/api/v1/private-purchases/qualify",
            json={
                "opportunity_ids": [str(row.id)],
                "force": True,
                "limit": 10,
            },
            headers=SALES,
        )

    assert single.status_code == 200, single.text
    assert single.json()["qualification_score"] == 9
    assert single.json()["fit_verdict"] == "pursue"
    assert single.json()["fit_reasons"][0]["code"] == "cpv_category_match"
    assert missing.status_code == 404
    assert viewer.status_code == 403
    assert batch.status_code == 200, batch.text
    assert batch.json()["evaluated"] == 2
    assert batch.json()["pursue"] == 1
    assert batch.json()["review"] == 1
    call = next(call for call in service.calls if call[0] == "qualify_batch")
    assert call[1]["actor"] == "sales"
    assert call[1]["opportunity_ids"] == [row.id]
    assert call[1]["force"] is True
    assert call[1]["limit"] == 10


def test_private_purchases_detail_and_discovery() -> None:
    client, service, _, _ = make_client()
    row = service.row
    with client:
        detail = client.get(f"/api/v1/private-purchases/{row.id}", headers=ADMIN)
        missing = client.get(f"/api/v1/private-purchases/{uuid4()}", headers=ADMIN)
        discovery = client.post(
            "/api/v1/private-purchases/discover",
            json={
                "select_all": False,
                "cpv_categories": ["waste_bags"],
                "cpv_codes": ["19640000"],
                "record_type": "private_supplier",
                "bundesland": "Bayern",
                "keyword": "Stretchfolie",
                "max_results": 5,
            },
            headers=ADMIN,
        )

    assert detail.status_code == 200, detail.text
    assert detail.json()["company_name"] == "Klinik Beispiel GmbH"
    assert detail.json()["cpv_codes"] == ["19640000"]
    assert missing.status_code == 404
    assert discovery.status_code == 200, discovery.text
    assert discovery.json()["inserted"] == 1
    call = next(call for call in service.calls if call[0] == "discover")
    assert call[1]["record_type"] == "private_supplier"
    assert call[1]["keyword"] == "Stretchfolie"
    assert call[1]["max_results"] == 5
    assert call[1]["actor"] == "admin"


def test_private_purchases_promote_and_draft_outreach() -> None:
    client, service, email, _ = make_client()
    row = service.row
    with client:
        customer = client.post(
            f"/api/v1/private-purchases/{row.id}/promote-customer",
            headers=ADMIN,
        )
        supplier = client.post(
            f"/api/v1/private-purchases/{row.id}/promote-supplier",
            headers=ADMIN,
        )
        sales_customer = client.post(
            f"/api/v1/private-purchases/{row.id}/promote-customer",
            headers=SALES,
        )
        sales_supplier = client.post(
            f"/api/v1/private-purchases/{row.id}/promote-supplier",
            headers=SALES,
        )
        draft = client.post(
            f"/api/v1/private-purchases/{row.id}/draft-outreach",
            json={"language": "de_en", "save_to_zoho": True},
            headers=SALES,
        )
        saved = client.put(
            f"/api/v1/private-purchases/{row.id}/draft-outreach",
            json={
                "recipient_email": "einkauf@example-buyer.de",
                "subject": "Angebot",
                "body": "Sehr geehrte Damen und Herren",
                "language": "de",
                "status": "pending_review",
                "save_to_zoho": True,
            },
            headers=SALES,
        )
        status_response = client.patch(
            f"/api/v1/private-purchases/{row.id}",
            json={"status": "contacted"},
            headers=ADMIN,
        )

    assert customer.status_code == 200, customer.text
    assert customer.json()["created"] is True
    assert supplier.status_code == 200, supplier.text
    assert sales_customer.status_code == 403
    assert sales_supplier.status_code == 403
    assert supplier.json()["supplier"]["relationship_type"] == "supplier"
    assert draft.status_code == 200, draft.text
    assert draft.json()["zoho_saved"] is True
    assert draft.json()["language"] == "de_en"
    assert saved.status_code == 200, saved.text
    assert saved.json()["status"] == "pending_review"
    assert len(email.calls) == 2
    assert status_response.status_code == 200, status_response.text
    assert status_response.json()["status"] == "contacted"


def test_private_purchases_export_xlsx_pdf_and_audit() -> None:
    client, _, _, audit = make_client()
    with client:
        xlsx = client.get(
            "/api/v1/private-purchases/export",
            params={"format": "xlsx", "record_type": "buyer", "cpv_categories": "waste_bags"},
            headers=ADMIN,
        )
        pdf = client.get(
            "/api/v1/private-purchases/export",
            params={"format": "pdf"},
            headers=ADMIN,
        )

    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "private-purchases" in xlsx.headers["content-disposition"]
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert [entry["event_type"].value for entry in audit.entries] == [
        "SYSTEM_EXPORT_GENERATED",
        "SYSTEM_EXPORT_GENERATED",
    ]
    assert audit.entries[0]["payload"]["scope"] == "private_purchases"


def test_private_purchases_csv_import_uploads_and_reports() -> None:
    client, service, _, _ = make_client()
    body = b"record_type,company_name,source_url\ncorporate_buyer_portal,Beispiel,https://example.test/\n"
    with client:
        response = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.csv", body, "text/csv")},
            headers=SALES,
        )
        viewer = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.csv", body, "text/csv")},
            headers=VIEWER,
        )
        anonymous = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.csv", body, "text/csv")},
        )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "filename": "leads.csv",
        "rows": 2,
        "stored": 1,
        "imported": 1,
        "updated": 0,
        "skipped": 1,
        "errors": ["Row 3: duplicate source_url https://example.test/ (already imported from row 2)"],
        "record_types": {"corporate_buyer_portal": 1},
        "cpv_categories": ["waste_bags"],
    }
    assert viewer.status_code == 403
    assert anonymous.status_code == 401
    call = next(call for call in service.calls if call[0] == "import")
    assert call[1][0] == body
    assert call[1][1] == {"filename": "leads.csv", "actor": "sales"}


def test_private_purchases_csv_import_validation_errors() -> None:
    client, _, _, _ = make_client()
    with client:
        wrong_type = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.xlsx", b"binary", "application/vnd.ms-excel")},
            headers=ADMIN,
        )
        empty = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.csv", b"", "text/csv")},
            headers=ADMIN,
        )
        missing_header = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.csv", b"MISSING_HEADER", "text/csv")},
            headers=ADMIN,
        )
        no_rows = client.post(
            "/api/v1/private-purchases/import",
            files={"file": ("leads.csv", b"NO_VALID_ROWS", "text/csv")},
            headers=ADMIN,
        )

    assert wrong_type.status_code == 400
    assert "expected a .csv file" in wrong_type.json()["detail"]
    assert empty.status_code == 400
    assert empty.json()["detail"] == "empty upload"
    assert missing_header.status_code == 422
    assert "missing required column(s): record_type" in missing_header.json()["detail"]
    assert no_rows.status_code == 422
    assert "no valid rows" in no_rows.json()["detail"]


def test_private_sources_crud_fetch_and_roles() -> None:
    client, service, _, _ = make_client()
    base = "/api/v1/private-purchases/sources"
    with client:
        listed = client.get(base, headers=VIEWER)
        created = client.post(
            base,
            json={
                "url": "https://buyer-portal.example/",
                "record_type": "corporate_buyer_portal",
                "name": "Buyer Portal GmbH",
                "cpv_categories": ["waste_bags"],
                "cpv_codes": ["19640000-4"],
                "bundesland": "Bayern",
                "notes": "RFQ portal",
            },
            headers=SALES,
        )
        duplicate = client.post(
            base,
            json={"url": "https://duplicate.example/"},
            headers=ADMIN,
        )
        unsafe = client.post(base, json={"url": "http://127.0.0.1/rfq"}, headers=ADMIN)
        public_portal = client.post(base, json={"url": "https://bund.de/x"}, headers=ADMIN)
        toggled = client.patch(f"{base}/{SOURCE_ID}", json={"enabled": False}, headers=ADMIN)
        missing = client.patch(
            f"{base}/{uuid4()}",
            json={"enabled": False},
            headers=ADMIN,
        )
        deleted = client.delete(f"{base}/{SOURCE_ID}", headers=ADMIN)
        fetch = client.post(
            f"{base}/fetch",
            json={"source_ids": [SOURCE_ID]},
            headers=ADMIN,
        )
        viewer_write = client.post(base, json={"url": "https://viewer.example/"}, headers=VIEWER)
        anonymous = client.get(base)

    assert listed.status_code == 200, listed.text
    assert listed.json()["count"] == 1
    assert listed.json()["sources"][0]["url"] == "https://buyer-portal.example/"
    assert created.status_code == 201, created.text
    assert created.json()["cpv_codes"] == ["19640000-4"]
    assert duplicate.status_code == 422
    assert "already exists" in duplicate.json()["detail"]
    assert unsafe.status_code == 422
    assert public_portal.status_code == 422
    assert toggled.status_code == 200, toggled.text
    assert toggled.json()["enabled"] is False
    assert missing.status_code == 404
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert fetch.status_code == 200, fetch.text
    assert fetch.json()["inserted"] == 1
    assert fetch.json()["updated"] == 1
    assert viewer_write.status_code == 403
    assert anonymous.status_code == 401

    add_call = next(call for call in service.calls if call[0] == "add_source")
    assert add_call[1]["record_type"] == "corporate_buyer_portal"
    assert add_call[1]["cpv_categories"] == ["waste_bags"]
    assert add_call[1]["actor"] == "sales"
    toggle_call = next(call for call in service.calls if call[0] == "set_source_enabled")
    assert str(toggle_call[1][0]) == SOURCE_ID
    assert toggle_call[1][1] is False
    assert toggle_call[1][2]["actor"] == "admin"
    fetch_call = next(call for call in service.calls if call[0] == "fetch_sources")
    assert [str(value) for value in fetch_call[1]["source_ids"]] == [SOURCE_ID]
    assert fetch_call[1]["actor"] == "admin"


def test_private_discovery_rejects_empty_cpv_selection() -> None:
    client, service, _, _ = make_client()

    async def reject_empty(**kwargs: Any) -> dict[str, Any]:
        if (
            kwargs.get("select_all") is False
            and not kwargs.get("cpv_categories")
            and not kwargs.get("cpv_codes")
        ):
            raise ValueError("at least one CPV category or code must be selected")
        service.calls.append(("discover", kwargs))
        return {"queries": [], "results": 0, "stored": 0, "inserted": 0, "updated": 0}

    service.discover = reject_empty  # type: ignore[method-assign]
    with client:
        response = client.post(
            "/api/v1/private-purchases/discover",
            json={"select_all": False, "cpv_categories": [], "cpv_codes": []},
            headers=ADMIN,
        )

    assert response.status_code == 422
    assert "at least one CPV category or code must be selected" in response.json()["detail"]


def test_private_discovery_payload_controls_custom_sources() -> None:
    client, service, _, _ = make_client()
    with client:
        response = client.post(
            "/api/v1/private-purchases/discover",
            json={
                "select_all": False,
                "cpv_categories": ["waste_bags"],
                "include_sources": False,
            },
            headers=ADMIN,
        )

    assert response.status_code == 200, response.text
    call = next(call for call in service.calls if call[0] == "discover")
    assert call[1]["include_sources"] is False
    assert call[1]["cpv_categories"] == ["waste_bags"]
