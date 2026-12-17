"""Tender upload, pgvector matching, pricing and workflow endpoints."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from time import perf_counter
from typing import Any, Literal, cast
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from src.agents.checkpoint import SqlAlchemyCheckpointSaver
from src.agents.graph import run_agent_async
from src.agents.nodes import price_offer
from src.agents.state import AgentState, initial_state
from src.api.context import build_agent_context
from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_clamav_scanner,
    get_object_storage,
    get_offer_repository,
    get_session,
    get_supplier_quote_repository,
    get_tender_repository,
    get_user_repository,
    get_workflow_checkpointer,
    require_roles,
)
from src.api.exporting import export_response
from src.api.metrics import observe_workflow
from src.api.schemas import (
    ConvertPrivateToTenderPayload,
    ManualTenderCreatePayload,
    MatchPayload,
    PricePayload,
    QualifyBatchPayload,
    QualifyTenderPayload,
    TenderOwnerPayload,
    WorkflowPayload,
    parse_customer_offer,
    parse_supplier_quotes,
)
from src.api.security import Principal, Role
from src.api.uploads import UploadTooLargeError, read_upload_limited
from src.config import Settings
from src.integrations.clamav_client import ClamAVError, ClamAVScanner
from src.integrations.minio_client import (
    MinioObjectStorage,
    ObjectStorageError,
    object_name_for_tender,
)
from src.models.enums import (
    AuditEventType,
    ClamAVStatus,
    CustomerOfferStatus,
    DocumentAccessStatus,
    DocumentGroup,
    DocumentSource,
    ProcurementProcedure,
    TenderSourceFormat,
    TenderStatus,
)
from src.models.orm import TenderDocument
from src.models.schemas import CustomerOffer, Tender
from src.parsers.gaeb_parser import GaebParseError, parse_gaeb
from src.parsers.pdf_parser import PdfParseError, PdfParserUnavailable, parse_pdf
from src.repositories.offer_repository import (
    OfferRepository,
    OfferRepositoryConflict,
    OfferRepositoryError,
)
from src.repositories.supplier_quote_repository import (
    SupplierQuoteRepository,
    SupplierQuoteRepositoryError,
)
from src.repositories.tender_qualification_repository import (
    document_dict,
    qualification_dict,
)
from src.repositories.tender_repository import (
    StoredTender,
    TenderRepository,
    TenderRepositoryError,
    build_manual_tender,
)
from src.repositories.user_repository import UserRepository
from src.services.approval_service import ApprovalService
from src.services.audit_service import AuditService, AuditServiceError
from src.services.cpv_registry import (
    CPV_CATEGORY_BY_SLUG,
    CpvSelection,
    cpv_categories_payload,
    resolve_cpv_selection,
    split_cpv_values,
)
from src.services.embedding_service import (
    EmbeddingError,
    HashingEmbeddingProvider,
    build_embedding_provider,
)
from src.services.entity_exports import build_tender_dataset
from src.services.hamburg_evergabe import canonical_hamburg_details_url
from src.services.matching_service import (
    HybridMatchingService,
    MatchingError,
    MatchResult,
    tender_item_embedding_text,
)
from src.services.portal_fetcher import PortalDocumentFetcher
from src.services.pricing_service import PricingError
from src.services.tender_documents import (
    DocumentIngestionError,
    DocumentIngestor,
    DocumentRejectedError,
    TenderDocumentError,
    classify_document_group,
    detect_mime_type,
    extract_document_text,
    load_tender_document,
)
from src.services.tender_qualification import (
    QualificationError,
    TenderQualificationService,
)
from src.services.tender_timeline import MILESTONE_FIELDS, timeline_from_documents

__all__ = ["router"]

router = APIRouter(prefix="/tenders", tags=["tenders"])
_EXPORT_LIMIT = 1_000_000
logger = logging.getLogger("yasmina.api.tenders")


def _match_payload(
    result: MatchResult,
    *,
    tender_item_id: str | None = None,
    lot_number: str | None = None,
) -> dict[str, Any]:
    candidate = result.candidate
    return {
        "catalog_article_id": candidate.id or None,
        "supplier_id": candidate.supplier_id,
        "supplier_name": candidate.supplier_name,
        "article_number": candidate.article_number,
        "description": candidate.description,
        "unit": candidate.unit.value if candidate.unit is not None else None,
        "unit_price_net": (
            format(candidate.unit_price_net, "f") if candidate.unit_price_net is not None else None
        ),
        "pack_size": candidate.pack_size,
        "moq": format(candidate.moq, "f") if candidate.moq is not None else None,
        "score": result.score,
        "lexical_score": result.lexical_score,
        "semantic_score": result.semantic_score,
        "matched_attributes": list(result.matched_attributes),
        "reasons": list(result.reasons),
        "tender_item_id": tender_item_id,
        "lot_number": lot_number,
    }


async def _tender_query_embeddings(
    items: list[Any],
    payload: MatchPayload,
    settings: Settings,
) -> tuple[list[list[float] | None], str]:
    """Resolve one query vector per position and its embedding-model label."""

    if payload.query_embedding is not None:
        if len(payload.query_embedding) != settings.embedding_dimensions:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"query_embedding must have {settings.embedding_dimensions} dimensions",
            )
        return [payload.query_embedding for _ in items], settings.embedding_model
    if not items:
        return [], settings.embedding_model
    try:
        provider = build_embedding_provider(settings)
        model_label = (
            f"hashing-{provider.dimensions}"
            if isinstance(provider, HashingEmbeddingProvider)
            else settings.embedding_model
        )
        texts = [tender_item_embedding_text(item) for item in items]
        vectors = await provider.embed(texts)
    except EmbeddingError as exc:
        logger.warning("tender matching embeddings unavailable, falling back to lexical: %s", exc)
        return [None for _ in items], settings.embedding_model
    except Exception as exc:  # pragma: no cover - provider-specific transport failure
        logger.warning("tender matching embeddings failed, falling back to lexical: %s", exc)
        return [None for _ in items], settings.embedding_model
    if len(vectors) != len(items) or any(len(vector) != settings.embedding_dimensions for vector in vectors):
        logger.warning("tender matching embeddings returned an unexpected shape; using lexical fallback")
        return [None for _ in items], settings.embedding_model
    return [list(vector) for vector in vectors], model_label


def _stored_payload(stored: StoredTender, *, include_documents: bool = False) -> dict[str, Any]:
    payload = stored.tender.model_dump(mode="json")
    portal_url = stored.tender.source_reference
    if not portal_url or not portal_url.startswith(("http://", "https://")):
        candidate = (stored.tender.metadata or {}).get("detail_url")
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            portal_url = candidate
    canonical_portal_url = canonical_hamburg_details_url(portal_url)
    if canonical_portal_url is not None:
        portal_url = canonical_portal_url
    payload["portal_url"] = portal_url
    payload["source_url"] = stored.tender.source_reference
    payload["document_access_status"] = stored.document_access_status
    payload["document_access_reason"] = stored.document_access_reason
    payload["qualification"] = qualification_dict(stored.qualification)
    payload["document_count"] = len(stored.documents)
    if include_documents:
        payload["documents"] = [document_dict(row) for row in stored.documents]
    return payload


def _tender_or_404(tender_id: UUID, stored: StoredTender | None) -> StoredTender:
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tender not found")
    return stored


def _zip_component(value: str) -> str:
    cleaned = Path(value.replace("\\", "/")).name.replace("\x00", "")
    return cleaned or "document"


def _zip_relative_path(row: TenderDocument) -> str:
    group_folder = "announcement" if row.document_group is DocumentGroup.ANNOUNCEMENT else "Further documents"
    relative = (row.relative_path or row.filename).replace("\\", "/")
    parts = [
        _zip_component(part) for part in PurePosixPath(relative).parts if part not in {"", ".", "..", "/"}
    ]
    return "/".join([group_folder, *(parts or [_zip_component(row.filename)])])


def _downloadable_documents(documents: tuple[TenderDocument, ...]) -> list[TenderDocument]:
    parent_ids = {row.parent_document_id for row in documents if row.parent_document_id}
    downloadable: list[TenderDocument] = []
    for row in documents:
        if row.clamav_status is not ClamAVStatus.CLEAN:
            continue
        suffix = Path(row.filename).suffix.casefold()
        if suffix == ".zip" and row.id in parent_ids:
            continue
        downloadable.append(row)
    return downloadable


def _iter_spool(spool: Any, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    while True:
        chunk = spool.read(chunk_size)
        if not chunk:
            break
        yield chunk


async def _stored_with_document(
    stored: StoredTender,
    storage: MinioObjectStorage,
) -> StoredTender:
    try:
        return await load_tender_document(stored, storage)
    except TenderDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


def _is_sales_only(principal: Principal) -> bool:
    return (
        Role.SALES in principal.roles
        and Role.ADMIN not in principal.roles
        and Role.VIEWER not in principal.roles
        and Role.APPROVER not in principal.roles
    )


def _ensure_tender_access(tender: Tender, principal: Principal) -> None:
    if _is_sales_only(principal) and tender.owner is not None and tender.owner != principal.sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="sales users may only access tenders they own",
        )


_UNASSIGNED_OWNER_VALUES = frozenset({"unassigned", "__unassigned__"})


async def _resolve_manual_owner(
    payload: ManualTenderCreatePayload | ConvertPrivateToTenderPayload,
    principal: Principal,
    users: UserRepository,
) -> str | None:
    """Resolve an explicit owner selection, preserving the Unassigned choice."""

    if not principal.has_any((Role.ADMIN,)):
        return principal.sub
    if "owner_id" not in payload.model_fields_set:
        return principal.sub
    raw = payload.owner_id
    if raw is None or raw.strip().casefold() in _UNASSIGNED_OWNER_VALUES:
        return None
    candidate = raw.strip()
    target = await users.get_by_username(candidate)
    if target is None:
        # An env-configured bootstrap admin has no users row; selecting the
        # current subject must not fail with 404.
        if candidate == principal.sub:
            return principal.sub
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="owner account not found")
    if not target.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="owner account is inactive",
        )
    return target.username


def _pdf_tender(filename: str, items: list[Any], warnings: list[str]) -> Tender:
    tender_id = uuid4()
    updated_items = [item.model_copy(update={"tender_id": tender_id}) for item in items]
    now = datetime.now(UTC)
    return Tender(
        id=tender_id,
        tender_number=(Path(filename).stem or "PDF-TENDER")[:64],
        title=(Path(filename).stem or "PDF tender")[:512],
        client_name="Unbekannter Auftraggeber",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.PDF_DOCLING,
        submission_deadline=now + timedelta(days=30),
        items=updated_items,
        metadata={"source_file": filename, "pdf_warnings": warnings},
    )


def _export_target(settings: Settings, raw: str) -> Path:
    root = settings.gaeb_export_dir.resolve()
    candidate = Path(raw)
    target = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="export_path must stay inside GAEB_EXPORT_DIR",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _cpv_selection(
    cpv_categories: list[str] | None,
    cpv_codes: list[str] | None,
    select_all: bool | None,
) -> CpvSelection | None:
    """Resolve query filters; ``None`` means no CPV restriction at all."""

    if select_all:
        return None
    if cpv_categories is None and cpv_codes is None and select_all is None:
        return None
    try:
        return resolve_cpv_selection(
            split_cpv_values(cpv_categories),
            split_cpv_values(cpv_codes),
            explicit=True,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


def _cpv_prefixes(selection: CpvSelection | None) -> list[str] | None:
    if selection is None:
        return None
    return list(selection.prefixes)


def _cpv_filter_labels(selection: CpvSelection | None) -> dict[str, str]:
    if selection is None:
        return {}
    if selection.is_empty:
        return {"CPV filter": "None"}
    labels = [
        CPV_CATEGORY_BY_SLUG[slug].label_en for slug in selection.categories if slug in CPV_CATEGORY_BY_SLUG
    ]
    return {
        "CPV categories": ", ".join(labels),
        "CPV codes": ", ".join(selection.codes[:12]) if selection.codes else "",
    }


@router.get("")
async def list_tenders(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    tender_status: TenderStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    recommendation: str | None = Query(
        default=None,
        pattern="^(recommended|consider|skip|needs_documents|unscored)$",
    ),
    readiness: str | None = Query(
        default=None,
        pattern="^(ready|missing_documents|missing_positions)$",
    ),
    min_score: int | None = Query(default=None, ge=1, le=10),
    max_score: int | None = Query(default=None, ge=1, le=10),
    hide_hard_blockers: bool = Query(default=False),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    sort_by: str | None = Query(default=None, pattern="^(fit_score_desc|newest)$"),
    repository: TenderRepository = Depends(get_tender_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """List tenders; sales users only see the tenders they own."""

    owner = principal.sub if _is_sales_only(principal) else None
    cpv = _cpv_selection(cpv_categories, cpv_codes, select_all)
    tenders = await repository.list_tenders(
        owner=owner,
        status=tender_status,
        q=q,
        recommendation=recommendation,
        readiness=readiness,
        min_score=min_score,
        max_score=max_score,
        hide_hard_blockers=hide_hard_blockers,
        cpv_prefixes=_cpv_prefixes(cpv),
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )
    total = await repository.count(
        owner=owner,
        status=tender_status,
        q=q,
        recommendation=recommendation,
        readiness=readiness,
        min_score=min_score,
        max_score=max_score,
        hide_hard_blockers=hide_hard_blockers,
        cpv_prefixes=_cpv_prefixes(cpv),
    )
    return {
        "tenders": [_stored_payload(stored) for stored in tenders],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/cpv-categories")
async def list_cpv_categories(
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Return the hierarchical CPV category/code registry."""

    return cpv_categories_payload()


@router.get("/export")
async def export_tenders(
    format_name: Literal["xlsx", "pdf"] = Query(alias="format"),
    tender_status: TenderStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    recommendation: str | None = Query(
        default=None,
        pattern="^(recommended|consider|skip|needs_documents|unscored)$",
    ),
    readiness: str | None = Query(
        default=None,
        pattern="^(ready|missing_documents|missing_positions)$",
    ),
    min_score: int | None = Query(default=None, ge=1, le=10),
    max_score: int | None = Query(default=None, ge=1, le=10),
    hide_hard_blockers: bool = Query(default=False),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    sort_by: str | None = Query(default=None, pattern="^(fit_score_desc|newest)$"),
    repository: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    owner = principal.sub if _is_sales_only(principal) else None
    cpv = _cpv_selection(cpv_categories, cpv_codes, select_all)
    rows = await repository.list_tenders(
        owner=owner,
        status=tender_status,
        q=q,
        recommendation=recommendation,
        readiness=readiness,
        min_score=min_score,
        max_score=max_score,
        hide_hard_blockers=hide_hard_blockers,
        cpv_prefixes=_cpv_prefixes(cpv),
        sort_by=sort_by,
        limit=_EXPORT_LIMIT,
        offset=0,
    )
    dataset = build_tender_dataset(
        rows,
        filter_labels={
            key: value
            for key, value in {
                "Status": tender_status.value if tender_status is not None else "",
                "Search": q,
                "Recommendation": recommendation,
                "Readiness": readiness,
                "Min score": str(min_score) if min_score is not None else "",
                "Max score": str(max_score) if max_score is not None else "",
                "Hide hard blockers": "Yes" if hide_hard_blockers else "",
                "Owner": owner or "",
                **_cpv_filter_labels(cpv),
            }.items()
            if value
        },
    )
    response = await export_response(dataset, format_name)
    await audit.append(
        event_type=AuditEventType.SYSTEM_EXPORT_GENERATED,
        actor=principal.sub,
        entity_type="tender",
        entity_id="export",
        payload={
            "format": format_name,
            "records": len(rows),
            "filters": dict(dataset.filters),
        },
    )
    return response


@router.post("/qualify-batch")
async def qualify_tenders_batch(
    payload: QualifyBatchPayload,
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Evaluate every stale/unscored tender, scoped to the caller's role.

    Called by **Qualify unscored** and after a company-profile version bump.
    Sales users only evaluate tenders they own; per-tender errors are returned
    instead of aborting the whole batch.
    """

    owner = principal.sub if _is_sales_only(principal) else None
    service = TenderQualificationService(
        session,
        settings,
        audit=audit,
    )
    result = await service.evaluate_batch(
        actor=principal.sub,
        owner=owner,
        tender_ids=payload.tender_ids,
        force=payload.force,
        use_llm=payload.use_llm,
        limit=settings.qualification_batch_limit,
    )
    return result


@router.get("/{tender_id}")
async def get_tender(
    tender_id: UUID,
    repository: TenderRepository = Depends(get_tender_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Return one tender with its positions, documents and qualification."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    return {
        "tender": _stored_payload(stored, include_documents=True),
        "document": {
            "filename": stored.source_filename,
            "available": bool(stored.source_object),
        },
    }


@router.post("/{tender_id}/qualify")
async def qualify_tender(
    tender_id: UUID,
    payload: QualifyTenderPayload,
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
    repository: TenderRepository = Depends(get_tender_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Evaluate one tender against the current capability profile."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    service = TenderQualificationService(session, settings, audit=audit)
    try:
        result = await service.evaluate(
            tender_id,
            actor=principal.sub,
            force=payload.force,
            use_llm=payload.use_llm,
        )
    except QualificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc
    return {
        "tender_id": str(tender_id),
        "created": result.created,
        "qualification": qualification_dict(result.qualification),
    }


@router.post("/{tender_id}/documents", status_code=status.HTTP_201_CREATED)
async def upload_tender_documents(
    tender_id: UUID,
    files: list[UploadFile] = File(...),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
    repository: TenderRepository = Depends(get_tender_repository),
    scanner: ClamAVScanner = Depends(get_clamav_scanner),
    storage: MinioObjectStorage = Depends(get_object_storage),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Upload and parse manual tender documents (ZIP/PDF/Excel/Word/GAEB).

    Every file is ClamAV-scanned before extraction. A ZIP is expanded with the
    traversal/size/depth safety policy; partial failures are reported per file.
    """

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="no files supplied")
    if len(files) > 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="at most 20 files may be uploaded at once",
        )
    ingestor = DocumentIngestor(session, storage, scanner, settings)
    uploaded: list[dict[str, Any]] = []
    uploaded_rows: list[TenderDocument] = []
    errors: list[dict[str, str]] = []
    for upload in files:
        filename = upload.filename or "document"
        try:
            data = await read_upload_limited(
                upload,
                settings.document_max_download_mb * 1024 * 1024,
            )
        except UploadTooLargeError as exc:
            errors.append({"filename": filename, "error": str(exc)})
            continue
        except Exception as exc:
            errors.append({"filename": filename, "error": f"cannot read upload: {exc}"})
            continue
        if not data:
            errors.append({"filename": filename, "error": "empty upload"})
            continue
        try:
            rows = await ingestor.ingest(
                tender_id=tender_id,
                filename=filename,
                data=data,
                source=DocumentSource.MANUAL_UPLOAD,
            )
        except DocumentRejectedError as exc:
            errors.append({"filename": filename, "error": str(exc)})
            continue
        except DocumentIngestionError as exc:
            errors.append({"filename": filename, "error": str(exc)})
            continue
        uploaded.extend(document_dict(row) for row in rows)
        uploaded_rows.extend(rows)

    refreshed = _tender_or_404(tender_id, await repository.get(tender_id))
    if uploaded_rows:
        existing_timeline = {field: getattr(refreshed.tender, field) for field in MILESTONE_FIELDS}
        timeline = timeline_from_documents(
            existing_timeline,
            (row.extracted_text for row in uploaded_rows),
            publication_date=refreshed.tender.publication_date,
        )
        if any(timeline[field] != existing_timeline[field] for field in MILESTONE_FIELDS):
            await repository.update_tender_fields(tender_id, timeline)
            refreshed = _tender_or_404(tender_id, await repository.get(tender_id))
    response = {
        "tender_id": str(tender_id),
        "uploaded": uploaded,
        "errors": errors,
        "document_access_status": refreshed.document_access_status,
        "documents": [document_dict(row) for row in refreshed.documents],
    }
    if not uploaded and errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=response,
        )
    return response


@router.get("/{tender_id}/documents/{doc_id}/download")
async def download_tender_document_file(
    tender_id: UUID,
    doc_id: UUID,
    repository: TenderRepository = Depends(get_tender_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Stream one clean tender document from object storage."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    row = next((item for item in stored.documents if item.id == doc_id), None)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="document not found")
    if row.clamav_status is not ClamAVStatus.CLEAN:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="quarantined or unscanned documents cannot be downloaded",
        )
    try:
        data = await storage.get_bytes(row.minio_object_key)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"object storage unavailable: {exc}",
        ) from exc
    filename = _zip_component(row.filename)
    ascii_name = filename.encode("ascii", "replace").decode("ascii")
    try:
        await audit.append(
            event_type=AuditEventType.TENDER_DOCUMENT_DOWNLOADED,
            actor=principal.sub,
            entity_type="tender_document",
            entity_id=str(row.id),
            payload={
                "tender_id": str(tender_id),
                "filename": filename,
                "document_group": row.document_group.value,
                "byte_size": row.byte_size,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc
    return Response(
        content=data,
        media_type=row.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


_PREVIEW_TEXT_LIMIT = 200_000
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"})
_BROWSER_PDF_MIME = "application/pdf"


def _document_or_404(stored: StoredTender, doc_id: UUID) -> TenderDocument:
    row = next((item for item in stored.documents if item.id == doc_id), None)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="document not found")
    return cast(TenderDocument, row)


def _preview_kind(row: TenderDocument) -> str:
    """Classify a document for in-app rendering without any download step."""

    mime = (row.mime_type or "").split(";", 1)[0].strip().lower()
    suffix = Path(row.filename).suffix.casefold()
    if mime == _BROWSER_PDF_MIME or suffix == ".pdf":
        return "pdf"
    if mime.startswith("image/") or suffix in _IMAGE_SUFFIXES:
        return "image"
    if row.extracted_text:
        return "text"
    return "binary"


@router.get("/{tender_id}/documents/{doc_id}/preview")
async def preview_tender_document(
    tender_id: UUID,
    doc_id: UUID,
    repository: TenderRepository = Depends(get_tender_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Describe how a document can be shown in the in-app viewer.

    The bytes themselves are streamed by the sibling ``/view`` endpoint; this
    payload only carries classification, bounded extracted text and the API
    paths so the dashboard never has to guess a media type.
    """

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    row = _document_or_404(stored, doc_id)
    if row.clamav_status is not ClamAVStatus.CLEAN:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="quarantined or unscanned documents cannot be previewed",
        )
    kind = _preview_kind(row)
    text: str | None = None
    truncated = False
    if kind == "text" and row.extracted_text:
        text = row.extracted_text[:_PREVIEW_TEXT_LIMIT]
        truncated = len(row.extracted_text) > _PREVIEW_TEXT_LIMIT
    return {
        "document": document_dict(row),
        "kind": kind,
        "filename": row.filename,
        "mime_type": row.mime_type,
        "text": text,
        "text_truncated": truncated,
        "inline_path": f"/tenders/{tender_id}/documents/{doc_id}/view",
        "download_path": f"/tenders/{tender_id}/documents/{doc_id}/download",
    }


@router.get("/{tender_id}/documents/{doc_id}/view")
async def view_tender_document_file(
    tender_id: UUID,
    doc_id: UUID,
    repository: TenderRepository = Depends(get_tender_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Stream one clean document inline so it opens in the viewer, not on disk."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    row = _document_or_404(stored, doc_id)
    if row.clamav_status is not ClamAVStatus.CLEAN:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="quarantined or unscanned documents cannot be viewed",
        )
    try:
        data = await storage.get_bytes(row.minio_object_key)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"object storage unavailable: {exc}",
        ) from exc
    filename = _zip_component(row.filename)
    ascii_name = filename.encode("ascii", "replace").decode("ascii")
    try:
        await audit.append(
            event_type=AuditEventType.TENDER_DOCUMENT_VIEWED,
            actor=principal.sub,
            entity_type="tender_document",
            entity_id=str(row.id),
            payload={
                "tender_id": str(tender_id),
                "filename": filename,
                "document_group": row.document_group.value,
                "byte_size": row.byte_size,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc
    media_type = row.mime_type or "application/octet-stream"
    if _preview_kind(row) == "pdf" and "pdf" not in media_type.lower():
        media_type = _BROWSER_PDF_MIME
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'inline; filename="{ascii_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{tender_id}/documents/download-all")
async def download_all_tender_documents(
    tender_id: UUID,
    repository: TenderRepository = Depends(get_tender_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> StreamingResponse:
    """Stream all clean documents as one grouped ZIP archive."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    documents = _downloadable_documents(stored.documents)
    if not documents:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="no clean downloadable documents",
        )

    spool = tempfile.SpooledTemporaryFile(  # noqa: SIM115 - streamed after return
        max_size=32 * 1024 * 1024, mode="w+b"
    )
    included: list[TenderDocument] = []
    used_names: set[str] = set()
    try:
        with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for row in documents:
                try:
                    data = await storage.get_bytes(row.minio_object_key)
                except ObjectStorageError:
                    continue
                name = _zip_relative_path(row)
                if name in used_names:
                    stem = Path(name).stem
                    suffix = Path(name).suffix
                    counter = 2
                    while f"{stem}-{counter}{suffix}" in used_names:
                        counter += 1
                    name = f"{stem}-{counter}{suffix}"
                used_names.add(name)
                archive.writestr(name, data)
                included.append(row)
        if not included:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="no clean downloadable documents",
            )
        size = spool.tell()
        spool.seek(0)
        filename = f"{_zip_component(stored.tender.tender_number)}-documents.zip"
        ascii_name = filename.encode("ascii", "replace").decode("ascii")
        await audit.append(
            event_type=AuditEventType.TENDER_DOCUMENTS_ZIPPED,
            actor=principal.sub,
            entity_type="tender",
            entity_id=str(tender_id),
            payload={
                "filename": filename,
                "document_count": len(included),
                "announcement_count": sum(
                    1 for row in included if row.document_group is DocumentGroup.ANNOUNCEMENT
                ),
                "byte_size": size,
            },
        )
        return StreamingResponse(
            _iter_spool(spool),
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
                ),
                "Content-Length": str(size),
                "X-Content-Type-Options": "nosniff",
            },
            background=BackgroundTask(spool.close),
        )
    except Exception:
        spool.close()
        raise


@router.post("/{tender_id}/documents/fetch")
async def fetch_tender_documents(
    tender_id: UUID,
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
    repository: TenderRepository = Depends(get_tender_repository),
    scanner: ClamAVScanner = Depends(get_clamav_scanner),
    storage: MinioObjectStorage = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Fetch public portal documents and fill missing milestones on demand."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    fetcher = PortalDocumentFetcher(
        session,
        settings,
        storage,
        scanner,
        audit=audit,
    )
    try:
        result = await fetcher.fetch(tender_id, actor=principal.sub)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    qualification = None
    try:
        qualification = await TenderQualificationService(
            session,
            settings,
            audit=audit,
        ).evaluate(tender_id, actor=principal.sub, force=True)
    except Exception as exc:
        result.errors.append(f"qualification refresh failed: {exc}")
    return {
        "tender_id": str(tender_id),
        "documents_url": result.documents_url,
        "documents_fetched": result.documents_fetched,
        "documents_skipped": result.documents_skipped,
        "login_required": result.login_required,
        "document_access_reason": getattr(result, "document_access_reason", None),
        "milestones_filled": result.milestones_filled,
        "errors": result.errors,
        "qualification": (
            qualification_dict(qualification.qualification) if qualification is not None else None
        ),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_manual_tender(
    payload: ManualTenderCreatePayload,
    repository: TenderRepository = Depends(get_tender_repository),
    users: UserRepository = Depends(get_user_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Create a manual tender or customer inquiry with normalized positions."""

    owner = await _resolve_manual_owner(payload, principal, users)

    try:
        tender = build_manual_tender(
            title=payload.title,
            description=payload.description,
            buyer_name=payload.buyer_name,
            buyer_email=str(payload.buyer_email) if payload.buyer_email else None,
            tender_number=payload.tender_number,
            source_portal=payload.source_portal,
            deadline_at=payload.deadline_at,
            cpv_codes=payload.cpv_codes,
            bundesland=payload.bundesland,
            owner=owner,
            vat_rate=payload.vat_rate,
            currency=payload.currency,
            positions=[position.model_dump() for position in payload.positions],
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    try:
        stored = await repository.save(tender)
    except TenderRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"tender could not be created: {exc}",
        ) from exc

    try:
        await audit.append(
            event_type=AuditEventType.TENDER_INGESTED,
            actor=principal.sub,
            entity_type="tender",
            entity_id=str(stored.tender.id),
            payload={
                "source_portal": payload.source_portal,
                "source_format": stored.tender.source_format.value,
                "tender_number": stored.tender.tender_number,
                "owner": stored.tender.owner,
                "position_count": len(stored.tender.items),
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc

    return {
        "tender_id": str(stored.tender.id),
        "tender": _stored_payload(stored),
    }


@router.patch("/{tender_id}/owner")
async def assign_tender_owner(
    tender_id: UUID,
    payload: TenderOwnerPayload,
    repository: TenderRepository = Depends(get_tender_repository),
    users: UserRepository = Depends(get_user_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Reassign a tender to another active account (admin only).

    Sales users create tenders that are owned by themselves; an admin can move a
    tender to the salesperson who will actually quote it.
    """

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    requested_owner = payload.owner.strip()
    target = await users.get_by_username(requested_owner)
    if target is None:
        # Bootstrap admins have no users row; assigning back to the authenticated
        # bootstrap subject is valid.
        if requested_owner == principal.sub:
            owner_value = principal.sub
        else:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="owner account not found")
    elif not target.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="owner account is inactive",
        )
    else:
        owner_value = target.username

    previous_owner = stored.tender.owner
    try:
        updated = await repository.set_owner(tender_id, owner_value)
    except TenderRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    try:
        await audit.append(
            event_type=AuditEventType.TENDER_OWNER_ASSIGNED,
            actor=principal.sub,
            entity_type="tender",
            entity_id=str(tender_id),
            payload={
                "previous_owner": previous_owner,
                "owner": updated.tender.owner,
                "tender_number": updated.tender.tender_number,
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc

    return {"tender": updated.tender.model_dump(mode="json")}


@router.get("/{tender_id}/document")
async def download_tender_document(
    tender_id: UUID,
    repository: TenderRepository = Depends(get_tender_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> Response:
    """Stream the original uploaded GAEB/PDF document from object storage."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    if not stored.source_object:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="this tender has no stored source document",
        )
    try:
        if not await storage.exists(stored.source_object):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="source document not found",
            )
        data = await storage.get_bytes(stored.source_object)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    filename = Path(stored.source_filename or stored.source_object).name
    filename = filename.replace('"', "").replace("\r", "").replace("\n", "")
    ascii_name = filename.encode("ascii", "replace").decode("ascii")
    media_type = "application/pdf" if filename.lower().endswith(".pdf") else "application/xml"
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
            )
        },
    )


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_tender(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
    repository: TenderRepository = Depends(get_tender_repository),
    scanner: ClamAVScanner = Depends(get_clamav_scanner),
    storage: MinioObjectStorage = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Scan, store in MinIO, parse and persist a GAEB/PDF tender."""

    filename = Path(file.filename or "upload").name or "upload"
    suffix = Path(filename).suffix.lower()
    if suffix not in {".x83", ".d83", ".pdf"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="unsupported file type; expected .x83, .d83 or .pdf",
        )

    try:
        data = await read_upload_limited(file, settings.max_upload_size_mb * 1024 * 1024)
    except UploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="empty upload")

    upload_id = uuid4()
    object_name = object_name_for_tender(upload_id, filename)

    try:
        scan = await scanner.scan_bytes(data)
    except ClamAVError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"malware scanner unavailable: {exc}",
        ) from exc

    try:
        await audit.record_clamav(
            actor=principal.sub,
            upload_id=str(upload_id),
            filename=filename,
            clean=scan.clean,
            signature=scan.signature,
            object_name=object_name,
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc

    if not scan.clean:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"malware detected: {scan.signature or 'unknown signature'}",
        )

    tmp = Path(tempfile.gettempdir()) / f"{uuid4().hex}{suffix}"
    tmp.write_bytes(data)
    warnings: list[str] = []
    document: Any = None
    try:
        if suffix == ".pdf":
            parsed_pdf = await run_in_threadpool(parse_pdf, tmp)
            tender = _pdf_tender(filename, list(parsed_pdf.items), list(parsed_pdf.warnings))
            warnings = list(parsed_pdf.warnings)
        else:
            parsed_gaeb = await run_in_threadpool(parse_gaeb, tmp)
            tender = parsed_gaeb.tender
            document = parsed_gaeb.document
            warnings = list(parsed_gaeb.warnings)
    except PdfParserUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except (GaebParseError, PdfParseError, ValidationError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    finally:
        tmp.unlink(missing_ok=True)

    tender = tender.model_copy(update={"source_reference": object_name, "owner": principal.sub})
    content_type = "application/pdf" if suffix == ".pdf" else "application/xml"
    try:
        await storage.put_bytes(object_name, data, content_type)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"object storage unavailable: {exc}",
        ) from exc

    try:
        stored = await repository.save(
            tender,
            source_filename=filename,
            source_object=object_name,
            document=document,
        )
    except TenderRepositoryError as exc:
        with contextlib.suppress(ObjectStorageError):
            await storage.delete(object_name)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    # Keep the source upload in the P10 document registry too, so qualification
    # can read eligibility text without re-downloading or re-scanning the file.
    try:
        extraction = await run_in_threadpool(
            extract_document_text,
            filename,
            data,
            text_limit=settings.document_text_limit,
        )
        session.add(
            TenderDocument(
                tender_id=stored.tender.id,
                filename=filename,
                mime_type=detect_mime_type(filename),
                byte_size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                minio_object_key=object_name,
                source=DocumentSource.MANUAL_UPLOAD,
                document_group=classify_document_group(filename),
                clamav_status=ClamAVStatus.CLEAN,
                extraction_status=extraction.status,
                extracted_text=extraction.text,
                extraction_metadata=extraction.metadata,
                extraction_error=extraction.error,
            )
        )
        await session.commit()
        await repository.set_document_access_status(stored.tender.id, DocumentAccessStatus.MANUAL_UPLOADED)
    except Exception as exc:  # the tender itself is already persisted
        await session.rollback()
        warnings.append(f"source document registry failed: {exc}")

    return {
        "tender_id": str(stored.tender.id),
        "tender": stored.tender.model_dump(mode="json"),
        "object_name": object_name,
        "warnings": warnings,
    }


@router.post("/{tender_id}/match")
async def match_tender(
    tender_id: UUID,
    payload: MatchPayload,
    session: AsyncSession = Depends(get_session),
    repository: TenderRepository = Depends(get_tender_repository),
    settings: Settings = Depends(get_app_settings),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Query catalogue embeddings from PostgreSQL and rank matches."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    embeddings, embedding_model = await _tender_query_embeddings(stored.tender.items, payload, settings)

    matcher = HybridMatchingService(embedding_model=embedding_model)
    matches: dict[str, list[dict[str, Any]]] = {}
    match_groups: list[dict[str, Any]] = []
    try:
        for item, query_embedding in zip(stored.tender.items, embeddings, strict=True):
            results = await matcher.match_database(
                session,
                item,
                query_embedding=query_embedding,
                limit=payload.limit,
                embedding_model=embedding_model,
            )
            if not results:
                continue
            candidates = [
                _match_payload(
                    result,
                    tender_item_id=str(item.id),
                    lot_number=item.lot,
                )
                for result in results
            ]
            match_groups.append(
                {
                    "position_number": item.position_number,
                    "lot_number": item.lot,
                    "tender_item_id": str(item.id),
                    "matches": candidates,
                }
            )
            key = item.position_number
            if key in matches:
                suffix = item.lot or str(item.id)
                key = f"{item.position_number} [{suffix}]"
                counter = 2
                while key in matches:
                    key = f"{item.position_number} [{suffix} #{counter}]"
                    counter += 1
            matches[key] = candidates
    except MatchingError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"catalogue database unavailable: {exc}",
        ) from exc

    return {"tender_id": str(tender_id), "matches": matches, "match_groups": match_groups}


@router.post("/{tender_id}/price")
async def price_tender(
    tender_id: UUID,
    payload: PricePayload,
    repository: TenderRepository = Depends(get_tender_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    settings: Settings = Depends(get_app_settings),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Price stored tender positions against supplied supplier quotes."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    stored = await _stored_with_document(stored, storage)
    try:
        quotes = parse_supplier_quotes(payload.supplier_quotes)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    context = build_agent_context(settings)
    state = initial_state(
        tender=stored.tender,
        supplier_quotes=quotes,
        request=payload.offer_request.to_request(),
        gaeb_document=stored.document,
    )
    try:
        result = price_offer(state, context)
    except PricingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    offer = result.get("offer")
    if offer is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"errors": result.get("errors", []), "warnings": result.get("warnings", [])},
        )
    return {
        "offer": offer.model_dump(mode="json"),
        "warnings": result.get("warnings", []),
        "line_previews": result.get("pricing_previews", []),
    }


async def _run_workflow_observed(
    state: AgentState,
    context: Any,
    *,
    checkpointer: SqlAlchemyCheckpointSaver,
    config: dict[str, Any],
) -> AgentState:
    """Run the LangGraph workflow and record its duration and outcome."""

    started = perf_counter()
    try:
        result = await run_agent_async(state, context, checkpointer=checkpointer, config=config)
    except Exception:
        observe_workflow("error", perf_counter() - started)
        raise
    observe_workflow(str(result.get("status") or "other"), perf_counter() - started)
    return result


@router.post("/{tender_id}/workflow")
async def run_tender_workflow(
    tender_id: UUID,
    payload: WorkflowPayload,
    repository: TenderRepository = Depends(get_tender_repository),
    offer_repository: OfferRepository = Depends(get_offer_repository),
    supplier_quote_repository: SupplierQuoteRepository = Depends(get_supplier_quote_repository),
    storage: MinioObjectStorage = Depends(get_object_storage),
    settings: Settings = Depends(get_app_settings),
    checkpointer: SqlAlchemyCheckpointSaver = Depends(get_workflow_checkpointer),
    principal: Principal = Depends(require_roles(Role.SALES, Role.ADMIN)),
) -> dict[str, Any]:
    """Run the LangGraph workflow; pending/approved status is returned as data."""

    stored = _tender_or_404(tender_id, await repository.get(tender_id))
    _ensure_tender_access(stored.tender, principal)
    stored = await _stored_with_document(stored, storage)
    try:
        quotes = parse_supplier_quotes(payload.supplier_quotes)
        offer = parse_customer_offer(payload.offer) if payload.offer is not None else None
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    existing_offer = await offer_repository.get_by_number(offer.offer_number) if offer is not None else None
    effective_owner = (
        (existing_offer.offer.owner if existing_offer is not None else None)
        or (offer.owner if offer is not None else None)
        or stored.tender.owner
        or principal.sub
    )
    workflow_self_approved = False
    if offer is not None and offer.approved_by:
        approver_key = offer.approved_by.strip().casefold()
        if approver_key in {
            effective_owner.strip().casefold(),
            principal.sub.strip().casefold(),
        }:
            if not settings.allow_self_approval:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="four-eyes principle: the offer owner cannot approve their own offer",
                )
            workflow_self_approved = True

    export_path = _export_target(settings, payload.export_path) if payload.export_path else None
    if export_path is not None:
        if offer is None or offer.status not in {
            CustomerOfferStatus.APPROVED,
            CustomerOfferStatus.SENT,
            CustomerOfferStatus.ACCEPTED,
        }:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="only an approved offer with a valid approver signature may be exported",
            )
        if not offer.ed25519_approval_signature or not offer.approval_payload_hash:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="approver signature is required before workflow export",
            )
        verifier = ApprovalService(settings.ed25519_approval_public_key)
        if not verifier.configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ED25519_APPROVAL_PUBLIC_KEY is not configured",
            )
        if not verifier.verify(offer):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="offer approver signature does not verify",
            )
    context = build_agent_context(settings)
    state = initial_state(
        tender=stored.tender,
        supplier_quotes=quotes,
        request=payload.offer_request.to_request(),
        offer=offer,
        gaeb_document=stored.document,
        export_path=str(export_path) if export_path else None,
    )
    try:
        result = await _run_workflow_observed(
            state,
            context,
            checkpointer=checkpointer,
            config={
                "configurable": {"thread_id": f"tender:{tender_id}:{payload.offer_request.offer_number}"}
            },
        )
    except PricingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    result_offer: CustomerOffer | None = result.get("offer")
    if result_offer is not None:
        updates: dict[str, Any] = {
            "gaeb_export_path": result.get("exported_path") or result_offer.gaeb_export_path,
        }
        if result_offer.ed25519_approval_signature is None:
            updates["owner"] = result_offer.owner or effective_owner
            if result_offer.self_approved or workflow_self_approved:
                updates["self_approved"] = True
        elif result_offer.owner is None and effective_owner is not None:
            candidate = result_offer.model_copy(update={"owner": effective_owner})
            verifier = ApprovalService(settings.ed25519_approval_public_key)
            if verifier.configured and verifier.verify(candidate):
                updates["owner"] = effective_owner
        result_offer = result_offer.model_copy(update=updates)
        # Offer lines reference supplier-quote lines by id, so the quotes used
        # for pricing must exist before the offer row is inserted. This also
        # makes dashboard-created manual quotes visible to the sourcing APIs.
        try:
            for supplier_quote in quotes:
                await supplier_quote_repository.save(supplier_quote)
        except SupplierQuoteRepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"supplier quote persistence failed: {exc}",
            ) from exc
        try:
            await offer_repository.save(result_offer)
        except OfferRepositoryConflict as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except OfferRepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"offer persistence failed: {exc}",
            ) from exc
    return {
        "status": result.get("status"),
        "offer": result_offer.model_dump(mode="json") if result_offer is not None else None,
        "triage": result.get("triage"),
        "errors": result.get("errors", []),
        "warnings": result.get("warnings", []),
        "line_previews": result.get("pricing_previews", []),
        "exported_path": result.get("exported_path"),
    }
