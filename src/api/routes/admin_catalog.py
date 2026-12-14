"""Admin catalogue override, browse, create and import endpoints."""

from __future__ import annotations

import csv
import io
import json
import logging
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from src.admin import CatalogSeedError, parse_catalog_rows
from src.api.deps import (
    get_app_settings,
    get_audit_service,
    get_catalog_repository,
    require_roles,
)
from src.api.schemas import CatalogArticleCreatePayload, CatalogOverridePayload
from src.api.security import Principal, Role
from src.api.uploads import UploadTooLargeError, read_upload_limited
from src.config import Settings
from src.models.enums import AuditEventType
from src.repositories.catalog_repository import (
    CatalogRepository,
    CatalogSeedItem,
    dedupe_catalog_items,
)
from src.services.audit_service import AuditService
from src.services.embedding_pipeline import embed_in_batches
from src.services.embedding_service import (
    EmbeddingError,
    EmbeddingProvider,
    HashingEmbeddingProvider,
    build_embedding_provider,
    embedding_text,
)

__all__ = ["router"]

logger = logging.getLogger("yasmina.api.admin_catalog")

router = APIRouter(prefix="/admin/catalog", tags=["admin-catalog"])
MAX_CATALOG_IMPORT_BYTES = 5 * 1024 * 1024


def _embedding_model_label(settings: Settings, provider: EmbeddingProvider) -> str:
    if isinstance(provider, HashingEmbeddingProvider):
        return f"hashing-{provider.dimensions}"
    return settings.embedding_model


async def _embed_catalog_items(items: list[CatalogSeedItem], settings: Settings) -> str:
    provider = build_embedding_provider(settings)
    model = _embedding_model_label(settings, provider)
    texts = [
        embedding_text(
            description=item.description,
            material=item.material.value if item.material else None,
            color=item.color.value if item.color else None,
            glove_size=item.glove_size.value,
            unit=item.unit.value if item.unit else None,
            pack_size=item.pack_size,
            attributes=item.attributes,
        )
        for item in items
    ]
    run = await embed_in_batches(
        provider,
        texts,
        batch_size=settings.embedding_batch_size,
        max_retries=settings.embedding_max_retries,
        backoff_seconds=settings.embedding_retry_backoff_seconds,
    )
    for item, vector in zip(items, run.vectors, strict=True):
        item.embedding = vector
        item.embedding_model = model
    return model


def _rows_from_upload(filename: str, data: bytes) -> list[dict[str, Any]]:
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".tsv", ".json", ".xlsx"}:
        raise CatalogSeedError("catalogue file must end in .csv, .tsv, .json or .xlsx")
    if suffix == ".xlsx":
        try:
            workbook = load_workbook(
                BytesIO(data),
                read_only=True,
                data_only=True,
                keep_links=False,
            )
        except (BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
            raise CatalogSeedError("cannot read XLSX catalogue: invalid workbook") from exc
        try:
            sheet = workbook.active
            iterator = sheet.iter_rows(values_only=True)
            headers = next(iterator, None)
            if headers is None:
                raise CatalogSeedError("XLSX catalogue is empty")
            normalized = [str(header).strip() if header is not None else "" for header in headers]
            rows: list[dict[str, Any]] = []
            for raw_row in iterator:
                if raw_row is None or all(value is None or str(value).strip() == "" for value in raw_row):
                    continue
                row: dict[str, Any] = {}
                for header, value in zip(normalized, raw_row, strict=False):
                    if header:
                        row[header] = value
                rows.append(row)
            return rows
        finally:
            workbook.close()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CatalogSeedError("catalogue file must be UTF-8 encoded") from exc
    if suffix == ".json":
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise CatalogSeedError(f"cannot read JSON catalogue: {exc}") from exc
        if isinstance(payload, dict):
            payload = payload.get("articles", payload.get("items"))
        if not isinstance(payload, list):
            raise CatalogSeedError("JSON catalogue must be a list or an object with 'articles'")
        if not all(isinstance(row, dict) for row in payload):
            raise CatalogSeedError("every JSON catalogue row must be an object")
        return [dict(row) for row in payload]

    delimiter = "\t" if suffix == ".tsv" else ","
    header = text.splitlines()[0] if text.splitlines() else ""
    if suffix == ".csv" and ";" in header and "," not in header:
        delimiter = ";"
    try:
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        return [dict(row) for row in reader]
    except csv.Error as exc:
        raise CatalogSeedError(f"cannot read CSV catalogue: {exc}") from exc


@router.get("/articles")
async def list_articles(
    supplier: str | None = Query(default=None, max_length=256),
    q: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    repository: CatalogRepository = Depends(get_catalog_repository),
    _: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Browse supplier catalogue articles across all suppliers."""

    articles, total = await repository.list_articles(
        supplier=supplier,
        q=q,
        limit=limit,
        offset=offset,
    )
    return {
        "articles": [article.as_dict() for article in articles],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/articles", status_code=status.HTTP_201_CREATED)
async def create_article(
    payload: CatalogArticleCreatePayload,
    repository: CatalogRepository = Depends(get_catalog_repository),
    settings: Settings = Depends(get_app_settings),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Create one catalogue article from the admin dashboard."""

    attributes = dict(payload.attributes)
    if payload.moq is not None:
        attributes["moq"] = format(payload.moq, "f")
    item = CatalogSeedItem(
        supplier_name=payload.supplier_name.strip(),
        article_number=payload.article_number.strip(),
        description=payload.description.strip(),
        material=payload.material,
        color=payload.color,
        glove_size=payload.glove_size,
        unit=payload.unit,
        unit_price_net=payload.unit_price_net,
        pack_size=payload.pack_size,
        attributes=attributes,
    )
    try:
        model = await _embed_catalog_items([item], settings)
    except EmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"catalogue embedding provider failed: {exc}",
        ) from exc
    try:
        article = await repository.create_article(item)
    except ValueError as exc:
        message = str(exc)
        code = (
            status.HTTP_409_CONFLICT if "already exists" in message else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(status_code=code, detail=message) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_CATALOG_ARTICLE_CREATED,
        actor=principal.sub,
        entity_type="catalog_article",
        entity_id=str(article.id),
        payload={
            "supplier_name": article.supplier_name,
            "article_number": article.article_number,
            "embedding_model": model,
        },
    )
    return {"article": article.as_dict()}


@router.post("/import", status_code=status.HTTP_201_CREATED)
async def import_catalog(
    file: UploadFile = File(...),
    ignore_manual_overrides: bool = Query(default=False),
    supplier: str | None = Query(default=None, max_length=256),
    repository: CatalogRepository = Depends(get_catalog_repository),
    settings: Settings = Depends(get_app_settings),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Import a CSV, TSV, JSON or XLSX catalogue file with embeddings and merge semantics."""

    filename = file.filename or "catalogue.csv"
    try:
        data = await read_upload_limited(file, MAX_CATALOG_IMPORT_BYTES)
    except UploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    try:
        rows = _rows_from_upload(filename, data)
        items = parse_catalog_rows(rows, default_supplier=supplier)
    except CatalogSeedError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    if not items:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="catalogue contains no rows",
        )
    unique_items, duplicates = dedupe_catalog_items(items)
    try:
        model = await _embed_catalog_items(unique_items, settings)
    except EmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"catalogue embedding provider failed: {exc}",
        ) from exc
    result = await repository.seed(
        unique_items,
        ignore_manual_overrides=ignore_manual_overrides,
    )
    await audit.append(
        event_type=AuditEventType.SYSTEM_CATALOG_IMPORTED,
        actor=principal.sub,
        entity_type="catalog_articles",
        entity_id="import",
        payload={
            "filename": filename,
            "articles": len(unique_items),
            "duplicates": duplicates,
            "suppliers": result.suppliers,
            "created": result.created,
            "updated": result.updated,
            "embedding_model": model,
            "ignore_manual_overrides": ignore_manual_overrides,
        },
    )
    return {
        "imported": {
            "articles": len(unique_items),
            "filename": filename,
            "embedding_model": model,
            **result.as_dict(),
        }
    }


@router.get("/overrides")
async def list_overrides(
    supplier: str | None = Query(default=None, max_length=256),
    article_number: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    repository: CatalogRepository = Depends(get_catalog_repository),
    _: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """List articles that currently have pinned manual merge fields."""

    overrides, total = await repository.list_manual_overrides(
        supplier=supplier,
        article_number=article_number,
        limit=limit,
        offset=offset,
    )
    return {
        "overrides": [override.as_dict() for override in overrides],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/overrides", status_code=status.HTTP_200_OK)
async def update_overrides(
    payload: CatalogOverridePayload,
    repository: CatalogRepository = Depends(get_catalog_repository),
    _: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Pin, replace or clear ``manual_overrides`` for one supplier article."""

    article = await repository.get_by_supplier_article(
        payload.supplier_name,
        payload.article_number,
    )
    if article is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="catalogue article not found",
        )
    try:
        if payload.mode == "clear":
            await repository.clear_manual_overrides(article.id, payload.fields or None)
        else:
            await repository.set_manual_overrides(
                article.id,
                payload.fields,
                mode=payload.mode,
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    updated = await repository.get_by_supplier_article(
        payload.supplier_name,
        payload.article_number,
    )
    if updated is None:  # pragma: no cover - row cannot disappear under the update
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="catalogue article not found",
        )
    return {"override": updated.as_dict()}
