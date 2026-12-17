"""Private-sector purchase discovery API."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response

from src.api.deps import (
    get_audit_service,
    get_email_account_service,
    get_private_purchases_service,
    get_user_repository,
    require_roles,
)
from src.api.exporting import export_response
from src.api.schemas import (
    ConvertPrivateToTenderPayload,
    PrivateDiscoveryPayload,
    PrivateOutreachGeneratePayload,
    PrivateOutreachSavePayload,
    PrivateQualifyPayload,
    PrivateSourceFetchPayload,
    PrivateSourcePayload,
    PrivateSourceStatusPayload,
    PrivateStatusPayload,
)
from src.api.security import Principal, Role
from src.api.uploads import UploadTooLargeError, read_upload_limited
from src.models.enums import AuditEventType
from src.repositories.user_repository import UserRepository
from src.services.audit_service import AuditService
from src.services.cpv_registry import resolve_cpv_selection, split_cpv_values
from src.services.email_accounts import EmailAccountService, EmailAccountServiceError
from src.services.private_procurement import (
    PrivateProcurementService,
    build_private_dataset,
    private_opportunity_payload,
)
from src.services.private_purchase_import import (
    MAX_PRIVATE_IMPORT_BYTES,
    PrivateImportError,
)

__all__ = ["router"]

router = APIRouter(prefix="/private-purchases", tags=["private-purchases"])

READ_ROLES = (Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)
WRITE_ROLES = (Role.ADMIN, Role.SALES)
RecordTypeFilter = Literal[
    "all",
    "buyer",
    "private_rfp",
    "private_supplier",
    "corporate_buyer_portal",
]


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="private opportunity not found")


def _source_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="private source not found")


def _value_error(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


_UNASSIGNED_OWNER_VALUES = frozenset({"unassigned", "__unassigned__"})


async def _resolve_private_owner(
    payload: ConvertPrivateToTenderPayload,
    principal: Principal,
    users: UserRepository,
) -> str | None:
    """Resolve the admin owner selection for a converted private lead."""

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
        if candidate == principal.sub:
            return principal.sub
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="owner account not found")
    if not target.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="owner account is inactive",
        )
    return target.username


def _cpv_labels(
    categories: list[str] | None,
    codes: list[str] | None,
    select_all: bool | None,
) -> dict[str, str]:
    if not split_cpv_values(categories) and not split_cpv_values(codes) and select_all is not False:
        return {}
    selection = resolve_cpv_selection(
        split_cpv_values(categories),
        split_cpv_values(codes),
        explicit=True,
    )
    return {
        "CPV categories": ", ".join(selection.categories) or "None",
        "CPV codes": ", ".join(selection.codes[:12]),
    }


@router.get("")
async def list_private_purchases(
    record_type: RecordTypeFilter = Query(default="all"),
    bundesland: str | None = Query(default=None, max_length=64),
    status_filter: Literal["new", "reviewed", "contacted", "promoted", "archived"] | None = Query(
        default=None,
        alias="status",
    ),
    search: str | None = Query(default=None, max_length=200),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    fit_verdict: Literal["all", "pursue", "review", "skip"] = Query(default="all"),
    min_score: int | None = Query(default=None, ge=1, le=10),
    max_score: int | None = Query(default=None, ge=1, le=10),
    sort_by: Literal[
        "discovered_at",
        "updated_at",
        "deadline_date",
        "company_name",
        "estimated_volume_net",
        "bundesland",
        "qualification_score",
    ] = Query(default="discovered_at"),
    sort_dir: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    try:
        result = await service.list_opportunities(
            record_type=record_type,
            bundesland=bundesland,
            status=status_filter,
            search=search,
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
            fit_verdict=fit_verdict,
            min_score=min_score,
            max_score=max_score,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise _value_error(exc) from exc
    return {
        **result,
        "filters": {
            "record_type": record_type,
            "bundesland": bundesland,
            "status": status_filter,
            "search": search,
            "fit_verdict": fit_verdict,
            "min_score": None if min_score is None else str(min_score),
            "max_score": None if max_score is None else str(max_score),
            **_cpv_labels(cpv_categories, cpv_codes, select_all),
        },
    }


@router.get("/export")
async def export_private_purchases(
    format_name: Literal["xlsx", "pdf"] = Query(alias="format"),
    record_type: RecordTypeFilter = Query(default="all"),
    bundesland: str | None = Query(default=None, max_length=64),
    status_filter: Literal["new", "reviewed", "contacted", "promoted", "archived"] | None = Query(
        default=None,
        alias="status",
    ),
    search: str | None = Query(default=None, max_length=200),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    fit_verdict: Literal["all", "pursue", "review", "skip"] = Query(default="all"),
    min_score: int | None = Query(default=None, ge=1, le=10),
    max_score: int | None = Query(default=None, ge=1, le=10),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
) -> Response:
    try:
        filters = service.build_filter(
            record_type=record_type,
            bundesland=bundesland,
            status=status_filter,
            search=search,
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
            fit_verdict=fit_verdict,
            min_score=min_score,
            max_score=max_score,
        )
    except ValueError as exc:
        raise _value_error(exc) from exc
    rows = await service.all(filters)
    dataset = build_private_dataset(
        rows,
        filter_labels={
            key: str(value)
            for key, value in {
                "Type": record_type,
                "Bundesland": bundesland,
                "Status": status_filter,
                "Search": search,
                "Fit verdict": None if fit_verdict == "all" else fit_verdict,
                "Minimum score": min_score,
                "Maximum score": max_score,
                **_cpv_labels(cpv_categories, cpv_codes, select_all),
            }.items()
            if value not in (None, "")
        },
    )
    response = await export_response(dataset, format_name)
    await audit.append(
        event_type=AuditEventType.SYSTEM_EXPORT_GENERATED,
        actor=principal.sub,
        entity_type="private_opportunity",
        entity_id="private-purchases",
        payload={
            "format": format_name,
            "scope": "private_purchases",
            "records": len(rows),
            "filters": dict(dataset.filters),
        },
    )
    return response


@router.post("/discover")
async def discover_private_purchases(
    payload: PrivateDiscoveryPayload | None = None,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    body = payload or PrivateDiscoveryPayload()
    try:
        return await service.discover(
            cpv_categories=body.cpv_categories,
            cpv_codes=body.cpv_codes,
            select_all=body.select_all,
            record_type=body.record_type,
            bundesland=body.bundesland,
            keyword=body.keyword,
            max_results=body.max_results,
            include_sources=body.include_sources,
            actor=principal.sub,
        )
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.get("/sources")
async def list_private_sources(
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """List the operator-added private source URLs and their fetch state."""

    return await service.list_sources()


@router.post("/sources", status_code=status.HTTP_201_CREATED)
async def create_private_source(
    payload: PrivateSourcePayload,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Register a private portal/RFQ/supplier URL for direct fetching."""

    try:
        return await service.add_source(
            url=payload.url,
            record_type=payload.record_type,
            name=payload.name,
            cpv_categories=payload.cpv_categories,
            cpv_codes=payload.cpv_codes,
            bundesland=payload.bundesland,
            notes=payload.notes,
            actor=principal.sub,
        )
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.post("/sources/fetch")
async def fetch_private_sources(
    payload: PrivateSourceFetchPayload | None = None,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Fetch all (or selected) enabled custom sources with per-source isolation."""

    body = payload or PrivateSourceFetchPayload()
    try:
        return await service.fetch_sources(
            source_ids=body.source_ids or None,
            actor=principal.sub,
        )
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.patch("/sources/{source_id}")
async def update_private_source(
    source_id: UUID,
    payload: PrivateSourceStatusPayload,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Enable or disable a custom source without touching its opportunities."""

    try:
        return await service.set_source_enabled(
            source_id,
            payload.enabled,
            actor=principal.sub,
        )
    except LookupError as exc:
        raise _source_not_found() from exc


@router.delete("/sources/{source_id}")
async def delete_private_source(
    source_id: UUID,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Remove a custom source; already fetched opportunities are kept."""

    try:
        return await service.delete_source(source_id, actor=principal.sub)
    except LookupError as exc:
        raise _source_not_found() from exc


@router.post("/import")
async def import_private_purchases_csv(
    file: UploadFile = File(...),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Upsert operator leads from a CSV export without deleting stored rows."""

    filename = file.filename or "private-purchases.csv"
    if Path(filename).suffix.lower() not in {".csv", ".txt"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="unsupported file type; expected a .csv file",
        )
    try:
        data = await read_upload_limited(file, MAX_PRIVATE_IMPORT_BYTES)
    except UploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="empty upload")
    try:
        return await service.import_csv(data, filename=filename, actor=principal.sub)
    except PrivateImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.post("/qualify")
async def qualify_private_purchases(
    payload: PrivateQualifyPayload | None = None,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Recompute deterministic Go/No-Go scores for a bounded lead batch."""

    body = payload or PrivateQualifyPayload()
    return await service.qualify_batch(
        actor=principal.sub,
        opportunity_ids=body.opportunity_ids or None,
        force=body.force,
        limit=body.limit,
    )


@router.get("/{opportunity_id}")
async def get_private_purchase(
    opportunity_id: UUID,
    principal: Principal = Depends(require_roles(*READ_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    row = await service.get(opportunity_id)
    if row is None:
        raise _not_found()
    return private_opportunity_payload(row)


@router.post("/{opportunity_id}/qualify")
async def qualify_private_purchase(
    opportunity_id: UUID,
    force: bool = Query(default=False),
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    """Evaluate one lead and persist its score, verdict, reasons and risks."""

    try:
        return await service.qualify_opportunity(
            opportunity_id,
            actor=principal.sub,
            force=force,
        )
    except LookupError as exc:
        raise _not_found() from exc


@router.patch("/{opportunity_id}")
async def update_private_purchase_status(
    opportunity_id: UUID,
    payload: PrivateStatusPayload,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    try:
        return await service.change_status(opportunity_id, payload.status, actor=principal.sub)
    except LookupError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.post("/{opportunity_id}/promote-customer")
async def promote_private_customer(
    opportunity_id: UUID,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    try:
        return await service.promote_customer(opportunity_id, actor=principal.sub)
    except LookupError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.post("/{opportunity_id}/promote-supplier")
async def promote_private_supplier(
    opportunity_id: UUID,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
) -> dict[str, Any]:
    try:
        return await service.promote_supplier(opportunity_id, actor=principal.sub)
    except LookupError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.post("/{opportunity_id}/convert-to-tender", status_code=status.HTTP_201_CREATED)
async def convert_private_opportunity_to_tender(
    opportunity_id: UUID,
    payload: ConvertPrivateToTenderPayload | None = None,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
    users: UserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    """Convert a private-sector lead into a formal MANUAL Tender."""

    body = payload or ConvertPrivateToTenderPayload()
    owner = await _resolve_private_owner(body, principal, users)
    try:
        return await service.convert_to_tender(
            opportunity_id,
            actor=principal.sub,
            owner=owner,
            title=body.title,
            description=body.description,
            buyer_name=body.buyer_name,
            buyer_email=str(body.buyer_email) if body.buyer_email else None,
            deadline_at=body.deadline_at,
            cpv_codes=body.cpv_codes,
            bundesland=body.bundesland,
            positions=[pos.model_dump() for pos in body.positions] if body.positions is not None else None,
        )
    except LookupError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _value_error(exc) from exc


@router.post("/{opportunity_id}/draft-outreach")
async def generate_private_outreach(
    opportunity_id: UUID,
    payload: PrivateOutreachGeneratePayload | None = None,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
    email_service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    body = payload or PrivateOutreachGeneratePayload()
    try:
        draft = await service.draft_outreach(
            opportunity_id,
            language=body.language,
            actor=principal.sub,
        )
    except LookupError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _value_error(exc) from exc
    zoho_saved = False
    zoho_error: str | None = None
    if body.save_to_zoho:
        try:
            await email_service.save_draft_to_zoho(
                to_emails=(draft["recipient_email"],) if draft["recipient_email"] else (),
                subject=draft["subject"],
                body_text=draft["body"],
                actor=principal.sub,
            )
            zoho_saved = True
        except (EmailAccountServiceError, ValueError) as exc:
            zoho_error = str(exc)
    return {**draft, "zoho_saved": zoho_saved, "zoho_error": zoho_error}


@router.put("/{opportunity_id}/draft-outreach")
async def save_private_outreach(
    opportunity_id: UUID,
    payload: PrivateOutreachSavePayload,
    principal: Principal = Depends(require_roles(*WRITE_ROLES)),
    service: PrivateProcurementService = Depends(get_private_purchases_service),
    email_service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    try:
        draft = await service.save_draft(
            opportunity_id,
            {
                "recipient_email": str(payload.recipient_email) if payload.recipient_email else "",
                "subject": payload.subject,
                "body": payload.body,
                "language": payload.language,
            },
            actor=principal.sub,
            status=payload.status,
        )
    except LookupError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _value_error(exc) from exc
    zoho_saved = False
    zoho_error: str | None = None
    if payload.save_to_zoho:
        try:
            await email_service.save_draft_to_zoho(
                to_emails=(draft["recipient_email"],) if draft.get("recipient_email") else (),
                subject=draft["subject"],
                body_text=draft["body"],
                actor=principal.sub,
            )
            zoho_saved = True
        except (EmailAccountServiceError, ValueError) as exc:
            zoho_error = str(exc)
    return {**draft, "zoho_saved": zoho_saved, "zoho_error": zoho_error}
