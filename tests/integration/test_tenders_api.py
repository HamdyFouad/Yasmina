"""Tender list/detail/document endpoint tests with injected repositories."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient

from src.api.deps import (
    get_audit_service,
    get_clamav_scanner,
    get_object_storage,
    get_session,
    get_tender_repository,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.models.enums import (
    AuditEventType,
    ClamAVStatus,
    DocumentExtractionStatus,
    DocumentGroup,
    DocumentSource,
    ProcurementProcedure,
    TenderSourceFormat,
    TenderStatus,
)
from src.models.orm import TenderDocument
from src.models.schemas import Tender
from src.repositories.tender_repository import StoredTender


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="tender-api-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


class FakeSession:
    async def get(self, model: Any, key: Any) -> None:
        return None

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: None))

    def add(self, row: Any) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def refresh(self, row: Any) -> None:
        return None


class FakeScanner:
    async def scan_bytes(self, data: bytes) -> Any:
        return SimpleNamespace(clean=True, signature=None)


class FakeTenderRepository:
    def __init__(self, stored: StoredTender) -> None:
        self.stored = stored
        self.list_calls: list[dict[str, Any]] = []

    async def get(self, tender_id: UUID) -> StoredTender | None:
        return self.stored if tender_id == self.stored.tender.id else None

    async def list_tenders(self, **kwargs: Any) -> list[StoredTender]:
        self.list_calls.append(kwargs)
        return [self.stored]

    async def count(self, **kwargs: Any) -> int:
        return 1

    async def update_tender_fields(self, tender_id: UUID, values: dict[str, Any]) -> StoredTender:
        self.stored = replace(
            self.stored,
            tender=self.stored.tender.model_copy(
                update={key: value for key, value in values.items() if hasattr(self.stored.tender, key)}
            ),
        )
        return self.stored


class FakeStorage:
    def __init__(self, *, present: bool = True, data: bytes = b"%PDF-1.7 fake") -> None:
        self.present = present
        self.data = data
        self.requested: list[str] = []

    async def exists(self, object_name: str) -> bool:
        return self.present

    async def get_bytes(self, object_name: str) -> bytes:
        self.requested.append(object_name)
        return self.data

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.requested.append(object_name)
        return object_name


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def make_document(
    tender_id: UUID,
    filename: str,
    *,
    group: DocumentGroup = DocumentGroup.FURTHER_DOCUMENTS,
    clamav: ClamAVStatus = ClamAVStatus.CLEAN,
    parent_id: UUID | None = None,
    mime_type: str | None = None,
    extracted_text: str | None = None,
) -> TenderDocument:
    return TenderDocument(
        id=uuid4(),
        tender_id=tender_id,
        parent_document_id=parent_id,
        filename=filename,
        mime_type=mime_type
        or ("application/pdf" if filename.endswith(".pdf") else "application/octet-stream"),
        byte_size=12,
        sha256="a" * 64,
        minio_object_key=f"tender-documents/{tender_id}/{filename}",
        source=DocumentSource.PORTAL_AUTO,
        document_group=group,
        relative_path=filename,
        clamav_status=clamav,
        extraction_status=DocumentExtractionStatus.EXTRACTED,
        extraction_metadata={},
        extracted_text=extracted_text,
    )


def make_tender(
    *,
    owner: str | None = None,
    status: TenderStatus = TenderStatus.PUBLISHED,
) -> Tender:
    return Tender(
        tender_number="T-2026-001",
        title="Papierhandtücher und Spender",
        client_name="Stadt Musterstadt",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.GAEB_X83,
        submission_deadline=datetime.now(UTC) + timedelta(days=14),
        status=status,
        owner=owner,
    )


def make_client(
    *,
    owner: str | None = None,
    source_object: str | None = "tenders/T-2026-001/tender.pdf",
    source_filename: str | None = "tender.pdf",
    storage_present: bool = True,
    documents: tuple[TenderDocument, ...] = (),
) -> tuple[TestClient, FakeTenderRepository, FakeStorage, Settings]:
    settings = make_settings()
    stored = StoredTender(
        tender=make_tender(owner=owner),
        source_filename=source_filename,
        source_object=source_object,
        documents=documents,
    )
    repository = FakeTenderRepository(stored)
    storage = FakeStorage(present=storage_present)
    app = create_app(settings, run_startup_checks=False)
    app.dependency_overrides[get_session] = lambda: FakeSession()
    app.dependency_overrides[get_tender_repository] = lambda: repository
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_audit_service] = lambda: FakeAudit()
    app.dependency_overrides[get_clamav_scanner] = lambda: FakeScanner()
    return TestClient(app), repository, storage, settings


def auth(settings: Settings, subject: str, roles: list[Role]) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(settings, subject, roles)}"}


def test_admin_can_list_and_open_tenders() -> None:
    client, repository, _, settings = make_client(owner="sales-a")
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        listed = client.get("/api/v1/tenders", headers=headers)
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["count"] == 1
        assert body["limit"] == 50
        assert body["offset"] == 0
        assert body["tenders"][0]["tender_number"] == "T-2026-001"
        assert repository.list_calls[0]["owner"] is None

        detail = client.get(f"/api/v1/tenders/{repository.stored.tender.id}", headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["tender"]["status"] == "PUBLISHED"
        assert detail.json()["document"] == {"filename": "tender.pdf", "available": True}

        document = client.get(
            f"/api/v1/tenders/{repository.stored.tender.id}/document",
            headers=headers,
        )
        assert document.status_code == 200
        assert document.headers["content-type"] == "application/pdf"
        assert 'filename="tender.pdf"' in document.headers["content-disposition"]
        assert document.content == b"%PDF-1.7 fake"


def test_tender_detail_exposes_portal_timeline_and_grouped_documents() -> None:
    tender_id = uuid4()
    posted_at = datetime.now(UTC)
    tender = make_tender().model_copy(
        update={
            "id": tender_id,
            "documents_url": "https://portal.example/42/documents",
            "published_at": posted_at,
            "questions_deadline_at": posted_at + timedelta(days=3),
            "bid_opening_at": posted_at + timedelta(days=12),
            "contract_start_at": posted_at + timedelta(days=20),
            "contract_end_at": posted_at + timedelta(days=400),
        }
    )
    documents = (
        make_document(tender_id, "Bekanntmachung.pdf", group=DocumentGroup.ANNOUNCEMENT),
        make_document(tender_id, "Leistungsverzeichnis.xlsx"),
    )
    client, _, _, settings = make_client()
    client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
        StoredTender(tender=tender, documents=documents)
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(f"/api/v1/tenders/{tender_id}", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()["tender"]
    assert payload["portal_url"] == tender.source_reference
    assert payload["documents_url"] == "https://portal.example/42/documents"
    assert payload["published_at"] is not None
    assert payload["questions_deadline_at"] is not None
    assert payload["bid_opening_at"] is not None
    assert payload["contract_start_at"] is not None
    assert payload["contract_end_at"] is not None
    assert {row["document_group"] for row in payload["documents"]} == {
        "announcement",
        "further_documents",
    }


def test_detail_falls_back_to_metadata_detail_url_for_portal_link() -> None:
    tender_id = uuid4()
    tender = make_tender().model_copy(
        update={
            "id": tender_id,
            "source_reference": "jaggaer-42",
            "metadata": {"detail_url": "https://portal.example/notice/42"},
        }
    )
    client, _, _, settings = make_client()
    client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
        StoredTender(tender=tender)
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(f"/api/v1/tenders/{tender_id}", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()["tender"]
    assert payload["portal_url"] == "https://portal.example/notice/42"
    assert payload["source_url"] == "jaggaer-42"


def test_manual_upload_fills_missing_timeline_from_extracted_text() -> None:
    client, repository, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.post(
            f"/api/v1/tenders/{repository.stored.tender.id}/documents",
            headers=headers,
            files=[
                (
                    "files",
                    (
                        "hinweise.csv",
                        b"Frist fuer Bieterfragen: 18.03.2026 um 12:00 Uhr\n",
                        "text/csv",
                    ),
                )
            ],
        )
    assert response.status_code == 201, response.text
    assert response.json()["uploaded"][0]["document_group"] == "further_documents"
    assert repository.stored.tender.questions_deadline_at is not None


def test_fetch_endpoint_returns_harvest_counts(monkeypatch: Any) -> None:
    class FakeFetcher:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def fetch(self, tender_id: UUID, *, actor: str) -> Any:
            return SimpleNamespace(
                documents_url="https://portal.example/42/documents",
                documents_fetched=2,
                documents_skipped=1,
                login_required=False,
                milestones_filled=3,
                errors=[],
            )

    class FakeQualificationService:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def evaluate(self, tender_id: UUID, *, actor: str, force: bool) -> Any:
            return SimpleNamespace(qualification=None)

    monkeypatch.setattr("src.api.routes.tenders.PortalDocumentFetcher", FakeFetcher)
    monkeypatch.setattr("src.api.routes.tenders.TenderQualificationService", FakeQualificationService)
    client, repository, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.post(
            f"/api/v1/tenders/{repository.stored.tender.id}/documents/fetch",
            headers=headers,
        )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["documents_url"] == "https://portal.example/42/documents"
    assert payload["documents_fetched"] == 2
    assert payload["documents_skipped"] == 1
    assert payload["milestones_filled"] == 3
    assert payload["qualification"] is None


def test_single_document_download_rejects_quarantined_files() -> None:
    tender_id = uuid4()
    clean = make_document(tender_id, "Bekanntmachung.pdf", group=DocumentGroup.ANNOUNCEMENT)
    bad = make_document(
        tender_id,
        "virus.pdf",
        clamav=ClamAVStatus.QUARANTINED,
    )
    client, _, _, settings = make_client(
        documents=(clean, bad),
    )
    client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
        StoredTender(tender=make_tender().model_copy(update={"id": tender_id}), documents=(clean, bad))
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        good = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{clean.id}/download",
            headers=headers,
        )
        rejected = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{bad.id}/download",
            headers=headers,
        )
    assert good.status_code == 200
    assert good.headers["content-disposition"].startswith("attachment;")
    assert rejected.status_code == 409


def test_download_all_builds_grouped_zip_and_skips_quarantined_and_container_zip() -> None:
    tender_id = uuid4()
    outer = make_document(tender_id, "Gesamtpaket.zip")
    child = make_document(
        tender_id,
        "Leistungsverzeichnis.xlsx",
        parent_id=outer.id,
    )
    notice = make_document(tender_id, "Bekanntmachung.pdf", group=DocumentGroup.ANNOUNCEMENT)
    bad = make_document(tender_id, "virus.pdf", clamav=ClamAVStatus.QUARANTINED)
    client, _, _, settings = make_client()
    client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
        StoredTender(
            tender=make_tender().model_copy(update={"id": tender_id}),
            documents=(outer, child, notice, bad),
        )
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(
            f"/api/v1/tenders/{tender_id}/documents/download-all",
            headers=headers,
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(response.content)) as archive:
        names = sorted(archive.namelist())
    assert names == [
        "Further documents/Leistungsverzeichnis.xlsx",
        "announcement/Bekanntmachung.pdf",
    ]


def test_document_preview_classifies_files_and_exposes_view_paths() -> None:
    tender_id = uuid4()
    pdf = make_document(tender_id, "Bekanntmachung.pdf", group=DocumentGroup.ANNOUNCEMENT)
    sheet = make_document(
        tender_id,
        "Leistungsverzeichnis.xlsx",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        extracted_text="Pos. | Artikel | Menge\n1 | Handtücher | 10",
    )
    image = make_document(tender_id, "Lageplan.png", mime_type="image/png")
    container = make_document(tender_id, "Gesamtpaket.zip")
    client, _, _, settings = make_client()
    client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
        StoredTender(
            tender=make_tender().model_copy(update={"id": tender_id}),
            documents=(pdf, sheet, image, container),
        )
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        pdf_preview = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{pdf.id}/preview",
            headers=headers,
        )
        sheet_preview = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{sheet.id}/preview",
            headers=headers,
        )
        image_preview = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{image.id}/preview",
            headers=headers,
        )
        binary_preview = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{container.id}/preview",
            headers=headers,
        )

    assert pdf_preview.status_code == 200, pdf_preview.text
    payload = pdf_preview.json()
    assert payload["kind"] == "pdf"
    assert payload["filename"] == "Bekanntmachung.pdf"
    assert payload["inline_path"] == f"/tenders/{tender_id}/documents/{pdf.id}/view"
    assert payload["download_path"].endswith("/download")
    assert payload["text"] is None

    assert sheet_preview.status_code == 200, sheet_preview.text
    assert sheet_preview.json()["kind"] == "text"
    assert "Handtücher" in (sheet_preview.json()["text"] or "")
    assert sheet_preview.json()["text_truncated"] is False

    assert image_preview.json()["kind"] == "image"
    assert binary_preview.json()["kind"] == "binary"
    assert binary_preview.json()["text"] is None


def test_document_view_streams_inline_bytes_and_audits_the_view() -> None:
    tender_id = uuid4()
    document = make_document(tender_id, "Bekanntmachung.pdf", group=DocumentGroup.ANNOUNCEMENT)
    client, _, storage, settings = make_client(documents=(document,))
    audit = FakeAudit()
    client.app.dependency_overrides[get_audit_service] = lambda: audit
    client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
        StoredTender(tender=make_tender().model_copy(update={"id": tender_id}), documents=(document,))
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{document.id}/view",
            headers=headers,
        )
        quarantined = make_document(
            tender_id,
            "virus.pdf",
            clamav=ClamAVStatus.QUARANTINED,
        )
        client.app.dependency_overrides[get_tender_repository] = lambda: FakeTenderRepository(
            StoredTender(
                tender=make_tender().model_copy(update={"id": tender_id}),
                documents=(quarantined,),
            )
        )
        rejected = client.get(
            f"/api/v1/tenders/{tender_id}/documents/{quarantined.id}/view",
            headers=headers,
        )

    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.content == storage.data
    assert response.headers["x-content-type-options"] == "nosniff"

    audit = client.app.dependency_overrides[get_audit_service]()
    assert audit.entries[-1]["event_type"] is AuditEventType.TENDER_DOCUMENT_VIEWED
    assert audit.entries[-1]["payload"]["filename"] == "Bekanntmachung.pdf"

    assert rejected.status_code == 409


def test_status_filter_and_pagination_are_forwarded() -> None:
    client, repository, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(
            "/api/v1/tenders",
            params={"status": "AWARDED", "limit": 10, "offset": 20},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        call = repository.list_calls[-1]
        assert call["status"] is TenderStatus.AWARDED
        assert call["limit"] == 10
        assert call["offset"] == 20
        assert response.json()["limit"] == 10
        assert response.json()["offset"] == 20

        invalid = client.get("/api/v1/tenders", params={"status": "NOPE"}, headers=headers)
        assert invalid.status_code == 422
        too_large = client.get("/api/v1/tenders", params={"limit": 500}, headers=headers)
        assert too_large.status_code == 422


def test_sales_users_only_see_their_own_tenders() -> None:
    client, repository, _, settings = make_client(owner="sales-a")
    headers = auth(settings, "sales-a", [Role.SALES])
    with client:
        listed = client.get("/api/v1/tenders", headers=headers)
        assert listed.status_code == 200, listed.text
        assert repository.list_calls[-1]["owner"] == "sales-a"

        detail = client.get(f"/api/v1/tenders/{repository.stored.tender.id}", headers=headers)
        assert detail.status_code == 200, detail.text

    other_client, other_repository, _, other_settings = make_client(owner="sales-b")
    other_headers = auth(other_settings, "sales-a", [Role.SALES])
    with other_client:
        forbidden = other_client.get(
            f"/api/v1/tenders/{other_repository.stored.tender.id}",
            headers=other_headers,
        )
        assert forbidden.status_code == 403
        assert "own" in forbidden.json()["detail"]

        document = other_client.get(
            f"/api/v1/tenders/{other_repository.stored.tender.id}/document",
            headers=other_headers,
        )
        assert document.status_code == 403


def test_sales_viewer_can_read_other_owners_tenders() -> None:
    client, repository, _, settings = make_client(owner="sales-b")
    headers = auth(settings, "sales-a", [Role.SALES, Role.VIEWER])
    with client:
        listed = client.get("/api/v1/tenders", headers=headers)
        assert listed.status_code == 200, listed.text
        detail = client.get(f"/api/v1/tenders/{repository.stored.tender.id}", headers=headers)
        assert detail.status_code == 200, detail.text
        document = client.get(
            f"/api/v1/tenders/{repository.stored.tender.id}/document",
            headers=headers,
        )
        assert document.status_code == 200, document.text


def test_viewer_can_read_tenders_and_documents() -> None:
    client, repository, _, settings = make_client(owner="sales-b")
    headers = auth(settings, "viewer-user", [Role.VIEWER])
    with client:
        listed = client.get("/api/v1/tenders", headers=headers)
        assert listed.status_code == 200, listed.text
        assert repository.list_calls[-1]["owner"] is None

        document = client.get(
            f"/api/v1/tenders/{repository.stored.tender.id}/document",
            headers=headers,
        )
        assert document.status_code == 200


def test_approver_can_read_tenders_and_documents() -> None:
    client, repository, _, settings = make_client(owner="sales-b")
    headers = auth(settings, "approver-user", [Role.APPROVER])
    with client:
        listed = client.get("/api/v1/tenders", headers=headers)
        assert listed.status_code == 200, listed.text
        assert repository.list_calls[-1]["owner"] is None

        detail = client.get(f"/api/v1/tenders/{repository.stored.tender.id}", headers=headers)
        assert detail.status_code == 200, detail.text

        cpv = client.get("/api/v1/tenders/cpv-categories", headers=headers)
        assert cpv.status_code == 200, cpv.text

        document = client.get(
            f"/api/v1/tenders/{repository.stored.tender.id}/document",
            headers=headers,
        )
        assert document.status_code == 200, document.text

        exported = client.get("/api/v1/tenders/export?format=xlsx", headers=headers)
        assert exported.status_code == 200, exported.text

        write = client.post(
            "/api/v1/tenders/qualify-batch",
            json={"force": False},
            headers=headers,
        )
        assert write.status_code == 403


def test_unknown_tender_and_missing_documents_return_404() -> None:
    client, _, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        assert client.get(f"/api/v1/tenders/{uuid4()}", headers=headers).status_code == 404
        assert client.get(f"/api/v1/tenders/{uuid4()}/document", headers=headers).status_code == 404

    no_source, repository, _, settings = make_client(source_object=None)
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with no_source:
        detail = no_source.get(f"/api/v1/tenders/{repository.stored.tender.id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["document"] == {"filename": "tender.pdf", "available": False}
        document = no_source.get(f"/api/v1/tenders/{repository.stored.tender.id}/document", headers=headers)
        assert document.status_code == 404

    missing_object, repository, _, settings = make_client(storage_present=False)
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with missing_object:
        document = missing_object.get(
            f"/api/v1/tenders/{repository.stored.tender.id}/document", headers=headers
        )
        assert document.status_code == 404


def test_document_filename_is_encoded_for_non_ascii_names() -> None:
    client, repository, _, settings = make_client(
        source_filename="Handtücher.pdf",
        source_object="tenders/T-2026-001/Handtücher.pdf",
    )
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        document = client.get(
            f"/api/v1/tenders/{repository.stored.tender.id}/document",
            headers=headers,
        )
        assert document.status_code == 200
        disposition = document.headers["content-disposition"]
        assert "filename*=UTF-8''Handt%C3%BCcher.pdf" in disposition
        assert 'filename="Handt?cher.pdf"' in disposition


def test_tender_endpoints_require_a_token() -> None:
    client, _, _, _ = make_client()
    with client:
        assert client.get("/api/v1/tenders").status_code == 401
        assert client.get(f"/api/v1/tenders/{uuid4()}").status_code == 401


def test_cpv_categories_endpoint_returns_the_registry() -> None:
    client, _, _, settings = make_client()
    headers = auth(settings, "viewer-user", [Role.VIEWER])
    with client:
        response = client.get("/api/v1/tenders/cpv-categories", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["default_select_all"] is True
    assert payload["total_codes"] > 0
    categories = {category["slug"]: category for category in payload["categories"]}
    assert "waste_bags" in categories
    assert "cleaning_reinigung" in categories
    assert "ppe_safety" in categories
    assert categories["ppe_safety"]["code_count"] == 3
    assert categories["ppe_safety"]["label_ar"]
    assert categories["ppe_safety"]["codes"][0]["base"] == "18143000"


def test_tender_list_applies_cpv_category_and_code_filters() -> None:
    client, repository, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        by_category = client.get(
            "/api/v1/tenders?cpv_categories=waste_bags",
            headers=headers,
        )
        assert by_category.status_code == 200, by_category.text
        prefixes = repository.list_calls[-1]["cpv_prefixes"]
        assert "19640000" in prefixes
        assert "18931000" in prefixes
        assert "39830000" not in prefixes

        by_code = client.get("/api/v1/tenders?cpv_codes=18143000-3", headers=headers)
        assert by_code.status_code == 200, by_code.text
        assert repository.list_calls[-1]["cpv_prefixes"] == ["18143000"]

        all_tenders = client.get("/api/v1/tenders?select_all=true", headers=headers)
        assert all_tenders.status_code == 200, all_tenders.text
        assert repository.list_calls[-1]["cpv_prefixes"] is None

        none = client.get("/api/v1/tenders?select_all=false", headers=headers)
        assert none.status_code == 200, none.text
        assert repository.list_calls[-1]["cpv_prefixes"] == []


def test_tender_list_rejects_unknown_cpv_category() -> None:
    client, _, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(
            "/api/v1/tenders?cpv_categories=not_a_category",
            headers=headers,
        )
    assert response.status_code == 422, response.text
    assert "unknown CPV category" in response.text


def test_tender_export_forwards_cpv_filters() -> None:
    client, repository, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        response = client.get(
            "/api/v1/tenders/export?format=xlsx&cpv_categories=ppe_safety",
            headers=headers,
        )
    assert response.status_code == 200, response.text
    assert repository.list_calls[-1]["cpv_prefixes"] == ["18143000", "18113000", "18141000"]


def test_readiness_filter_is_forwarded_and_validated() -> None:
    client, repository, _, settings = make_client()
    headers = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        missing_docs = client.get(
            "/api/v1/tenders",
            params={"readiness": "missing_documents"},
            headers=headers,
        )
        assert missing_docs.status_code == 200, missing_docs.text
        assert repository.list_calls[-1]["readiness"] == "missing_documents"

        ready = client.get("/api/v1/tenders", params={"readiness": "ready"}, headers=headers)
        assert ready.status_code == 200, ready.text
        assert repository.list_calls[-1]["readiness"] == "ready"

        invalid = client.get("/api/v1/tenders", params={"readiness": "nope"}, headers=headers)
        assert invalid.status_code == 422

        exported = client.get(
            "/api/v1/tenders/export?format=xlsx&readiness=missing_positions",
            headers=headers,
        )
        assert exported.status_code == 200, exported.text
        assert repository.list_calls[-1]["readiness"] == "missing_positions"


class _FakeBatchQualificationService:
    calls: list[dict[str, Any]] = []

    def __init__(self, session: Any, settings: Any, *, audit: Any = None) -> None:
        self.session = session
        self.settings = settings
        self.audit = audit

    async def evaluate_batch(self, **kwargs: Any) -> dict[str, Any]:
        type(self).calls.append(kwargs)
        return {
            "evaluated": 1,
            "created": 1,
            "updated": 0,
            "skipped": 0,
            "errors": [],
            "results": [],
        }


def test_qualify_batch_is_owner_scoped_for_sales_and_admin_only_for_viewers(
    monkeypatch: Any,
) -> None:
    _FakeBatchQualificationService.calls = []
    monkeypatch.setattr(
        "src.api.routes.tenders.TenderQualificationService",
        _FakeBatchQualificationService,
    )
    client, _, _, settings = make_client(owner="sales-a")
    tender_id = uuid4()
    admin = auth(settings, "admin-user", [Role.ADMIN])
    sales = auth(settings, "sales-a", [Role.SALES])
    viewer = auth(settings, "viewer-user", [Role.VIEWER])

    with client:
        admin_response = client.post(
            "/api/v1/tenders/qualify-batch",
            json={"force": False, "tender_ids": [str(tender_id)]},
            headers=admin,
        )
        sales_response = client.post(
            "/api/v1/tenders/qualify-batch",
            json={"force": False},
            headers=sales,
        )
        viewer_response = client.post(
            "/api/v1/tenders/qualify-batch",
            json={"force": False},
            headers=viewer,
        )

    assert admin_response.status_code == 200, admin_response.text
    assert sales_response.status_code == 200, sales_response.text
    assert viewer_response.status_code == 403

    admin_call, sales_call = _FakeBatchQualificationService.calls
    assert admin_call["actor"] == "admin-user"
    assert admin_call["owner"] is None
    assert admin_call["tender_ids"] == [tender_id]
    assert admin_call["force"] is False
    assert sales_call["actor"] == "sales-a"
    assert sales_call["owner"] == "sales-a"
    assert sales_call["tender_ids"] is None
    assert sales_response.json()["evaluated"] == 1
