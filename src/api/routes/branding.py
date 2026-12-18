"""Workspace branding metadata and admin-managed custom logo."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status

from src.api.deps import get_audit_service, get_object_storage, require_roles
from src.api.security import Principal, Role
from src.api.uploads import UploadTooLargeError, read_upload_limited
from src.integrations.minio_client import ObjectStorageError
from src.models.enums import AuditEventType
from src.services.audit_service import AuditService, AuditServiceError
from src.services.branding import (
    MAX_LOGO_BYTES,
    BrandingValidationError,
    delete_logo,
    load_logo,
    metadata_payload,
    read_branding_metadata,
    save_logo,
    validate_logo_upload,
)

__all__ = ["router"]

logger = logging.getLogger("yasmina.api.branding")

router = APIRouter(tags=["branding"])

_EXTENSIONS_BY_TYPE = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}


@router.get("/branding")
async def get_branding(
    storage: Any = Depends(get_object_storage),
) -> dict[str, Any]:
    """Public branding metadata used by the sign-in and operator shell."""

    metadata = await read_branding_metadata(storage)
    return metadata_payload(metadata)


@router.get("/branding/logo")
async def get_branding_logo(
    storage: Any = Depends(get_object_storage),
) -> Response:
    """Serve the uploaded custom logo, or 404 so clients fall back to the default."""

    loaded = await load_logo(storage)
    if loaded is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no custom logo configured")
    metadata, data = loaded
    extension = _EXTENSIONS_BY_TYPE.get(metadata.content_type, "img")
    filename = f"logo.{extension}"
    return Response(
        content=data,
        media_type=metadata.content_type,
        headers={
            "Cache-Control": "no-cache, max-age=0, must-revalidate",
            "ETag": f'"{metadata.version}"',
            "Content-Disposition": f'inline; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/branding/logo")
async def upload_branding_logo(
    file: UploadFile = File(...),
    storage: Any = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Admin-only upload/replacement of the workspace logo."""

    try:
        data = await read_upload_limited(file, MAX_LOGO_BYTES)
    except UploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    try:
        validated = validate_logo_upload(
            data,
            filename=file.filename,
            declared_content_type=file.content_type,
        )
    except BrandingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    try:
        metadata = await save_logo(storage, validated, uploaded_by=principal.sub)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="branding storage is unavailable",
        ) from exc
    try:
        await audit.append(
            event_type=AuditEventType.SYSTEM_BRANDING_LOGO_UPDATED,
            actor=principal.sub,
            entity_type="branding",
            entity_id="logo",
            payload={
                "filename": metadata.filename,
                "content_type": metadata.content_type,
                "size": metadata.size,
                "sha256_prefix": metadata.version,
            },
        )
    except AuditServiceError as exc:
        logger.warning("branding logo uploaded but audit logging failed: %s", exc)
    return metadata_payload(metadata)


@router.delete("/branding/logo")
async def reset_branding_logo(
    storage: Any = Depends(get_object_storage),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Admin-only reset back to the built-in default mark."""

    try:
        await delete_logo(storage)
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="branding storage is unavailable",
        ) from exc
    try:
        await audit.append(
            event_type=AuditEventType.SYSTEM_BRANDING_LOGO_RESET,
            actor=principal.sub,
            entity_type="branding",
            entity_id="logo",
            payload={},
        )
    except AuditServiceError as exc:
        logger.warning("branding logo reset but audit logging failed: %s", exc)
    return metadata_payload(None)
