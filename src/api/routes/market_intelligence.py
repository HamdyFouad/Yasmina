"""Market intelligence: awarded contracts, winner analytics and outreach drafts."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, EmailStr, Field

from src.api.deps import (
    get_email_account_service,
    get_market_intelligence_service,
    require_roles,
)
from src.api.exporting import export_response
from src.api.security import Principal, Role
from src.models.enums import AuditEventType, OutreachDraftStatus
from src.repositories.award_repository import AwardFilter
from src.services.award_intelligence import AwardIntelligenceService
from src.services.cpv_registry import (
    CPV_CATEGORY_BY_SLUG,
    CpvSelection,
    resolve_cpv_selection,
    split_cpv_values,
)
from src.services.email_accounts import EmailAccountService, EmailAccountServiceError
from src.services.entity_exports import build_market_dataset

__all__ = ["router"]

router = APIRouter(prefix="/market-intelligence", tags=["market-intelligence"])

READ_ROLES = (Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)


class AwardSyncPayload(BaseModel):
    year: int | None = Field(default=None, ge=2000, le=2100)
    keyword: str | None = Field(default=None, max_length=200)
    cpv_categories: list[str] | None = None
    cpv_codes: list[str] | None = None
    select_all: bool | None = None


class PromotePayload(BaseModel):
    relationship_type: str = Field(
        default="supplier",
        pattern="^(subcontracting_partner|supplier|competitor)$",
    )


class DraftGeneratePayload(BaseModel):
    language: str = Field(default="de", pattern="^(de|de_en)$")
    save_to_zoho: bool = False


class DraftSavePayload(BaseModel):
    recipient_email: EmailStr | None = None
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=20_000)
    language: str = Field(default="de", pattern="^(de|de_en)$")
    status: str = Field(default="pending_review", pattern="^(draft|pending_review)$")
    save_to_zoho: bool = False


class DraftSendPayload(BaseModel):
    recipient_email: EmailStr
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=20_000)
    language: str | None = Field(default=None, pattern="^(de|de_en)$")
    confirm: bool = False


def _tier(value: str | None) -> str | None:
    if value in {None, "", "all"}:
        return None
    if value not in {"small", "medium", "large"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="size_tier must be small, medium or large",
        )
    return value


def _cpv_selection(
    cpv_categories: list[str] | None,
    cpv_codes: list[str] | None,
    select_all: bool | None,
) -> CpvSelection | None:
    """Resolve market filters; ``None`` means no CPV restriction."""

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


def _cpv_prefixes(selection: CpvSelection | None) -> tuple[str, ...] | None:
    return None if selection is None else tuple(selection.prefixes)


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


def _filter(
    year: int | None,
    bundesland: str | None,
    search: str | None,
    cpv_prefixes: tuple[str, ...] | None = None,
) -> AwardFilter:
    return AwardFilter(
        year=year,
        bundesland=bundesland or None,
        search=search or None,
        cpv_prefixes=cpv_prefixes,
    )


@router.get("/years")
async def list_award_years(
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, Any]:
    return {"years": await service.repository.distinct_years()}


@router.get("/winners")
async def list_winners(
    year: int | None = Query(default=None, ge=2000, le=2100),
    bundesland: str | None = Query(default=None, max_length=64),
    size_tier: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    sort_by: str = Query(default="wins_count"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, Any]:
    allowed = {
        "wins_count",
        "total_awarded_value_net",
        "win_share_count_pct",
        "latest_award_date",
        "winner_name",
    }
    if sort_by not in allowed:
        raise HTTPException(status_code=422, detail="unsupported sort_by")
    cpv = _cpv_selection(cpv_categories, cpv_codes, select_all)
    return await service.winners(
        _filter(year, bundesland, search, _cpv_prefixes(cpv)),
        size_tier=_tier(size_tier),
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
    )


@router.get("/awards")
async def list_awarded_contracts(
    year: int | None = Query(default=None, ge=2000, le=2100),
    bundesland: str | None = Query(default=None, max_length=64),
    size_tier: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    sort_by: str = Query(default="award_date"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, Any]:
    allowed = {"award_date", "awarded_value_net", "winner_name", "winner_bundesland", "title"}
    if sort_by not in allowed:
        raise HTTPException(status_code=422, detail="unsupported sort_by")
    cpv = _cpv_selection(cpv_categories, cpv_codes, select_all)
    return await service.awards(
        _filter(year, bundesland, search, _cpv_prefixes(cpv)),
        size_tier=_tier(size_tier),
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
    )


@router.get("/analytics")
async def award_analytics(
    year: int | None = Query(default=None, ge=2000, le=2100),
    bundesland: str | None = Query(default=None, max_length=64),
    size_tier: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, Any]:
    cpv = _cpv_selection(cpv_categories, cpv_codes, select_all)
    return await service.analytics(
        _filter(year, bundesland, search, _cpv_prefixes(cpv)),
        size_tier=_tier(size_tier),
    )


@router.get("/export")
async def export_market_intelligence(
    format_name: Literal["xlsx", "pdf"] = Query(alias="format"),
    scope: Literal["winners", "awards"] = Query(default="winners"),
    year: int | None = Query(default=None, ge=2000, le=2100),
    bundesland: str | None = Query(default=None, max_length=64),
    size_tier: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    cpv_categories: list[str] | None = Query(default=None),
    cpv_codes: list[str] | None = Query(default=None),
    select_all: bool | None = Query(default=None),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
) -> Response:
    tier = _tier(size_tier)
    cpv = _cpv_selection(cpv_categories, cpv_codes, select_all)
    dataset = await build_market_dataset(
        service,
        _filter(year, bundesland, search, _cpv_prefixes(cpv)),
        scope=scope,
        size_tier=tier,
        filter_labels={
            key: str(value)
            for key, value in {
                "Year": year,
                "Bundesland": bundesland,
                "Size tier": tier,
                "Search": search,
                "Scope": scope,
                **_cpv_filter_labels(cpv),
            }.items()
            if value not in (None, "")
        },
    )
    response = await export_response(dataset, format_name)
    await service.audit.append(
        event_type=AuditEventType.SYSTEM_EXPORT_GENERATED,
        actor=principal.sub,
        entity_type="awarded_contract",
        entity_id="market-intelligence",
        payload={
            "format": format_name,
            "scope": scope,
            "records": sum(len(table.rows) for table in dataset.tables),
            "filters": dict(dataset.filters),
        },
    )
    return response


@router.post("/sync")
async def sync_awards(
    payload: AwardSyncPayload | None = None,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
) -> dict[str, Any]:
    body = payload or AwardSyncPayload()
    try:
        return await service.sync(
            year=body.year,
            keyword=body.keyword,
            cpv_categories=body.cpv_categories,
            cpv_codes=body.cpv_codes,
            select_all=body.select_all,
            actor=principal.sub,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.post("/{award_id}/promote-supplier")
async def promote_winner(
    award_id: UUID,
    payload: PromotePayload | None = None,
    principal: Principal = Depends(require_roles(Role.ADMIN)),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
) -> dict[str, Any]:
    body = payload or PromotePayload()
    try:
        return await service.promote(
            award_id,
            relationship_type=body.relationship_type,
            actor=principal.sub,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/{award_id}/draft-outreach")
async def generate_outreach_draft(
    award_id: UUID,
    payload: DraftGeneratePayload | None = None,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    email_service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    body = payload or DraftGeneratePayload()
    try:
        draft = await service.draft_outreach(
            award_id,
            language=body.language,
            actor=principal.sub,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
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


@router.put("/{award_id}/draft-outreach")
async def save_outreach_draft(
    award_id: UUID,
    payload: DraftSavePayload,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    email_service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    try:
        draft = await service.save_draft(
            award_id,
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
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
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


@router.post("/{award_id}/draft-outreach/send")
async def send_outreach_draft(
    award_id: UUID,
    payload: DraftSendPayload,
    principal: Principal = Depends(require_roles(Role.ADMIN, Role.SALES)),
    service: AwardIntelligenceService = Depends(get_market_intelligence_service),
    email_service: EmailAccountService = Depends(get_email_account_service),
) -> dict[str, Any]:
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="explicit operator confirmation is required before sending",
        )
    award = await service.repository.get(award_id)
    if award is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="award not found")
    existing_language = (award.outreach_draft_json or {}).get("language")
    language = (
        payload.language or (existing_language if existing_language in {"de", "de_en"} else None) or "de"
    )
    account = await email_service.accounts.get_default_active()
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="connect an active Zoho Mail account before sending outreach e-mails",
        )
    try:
        message = await email_service.send_message(
            account.id,
            to_emails=(str(payload.recipient_email),),
            cc_emails=(),
            subject=payload.subject,
            body_text=payload.body,
            actor=principal.sub,
        )
    except EmailAccountServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"outreach e-mail could not be sent: {exc}",
        ) from exc
    draft = await service.save_draft(
        award_id,
        {
            "recipient_email": str(payload.recipient_email),
            "subject": payload.subject,
            "body": payload.body,
            "language": language,
        },
        actor=principal.sub,
        status=OutreachDraftStatus.PENDING_REVIEW.value,
    )
    await service.mark_sent(award_id, draft=draft, actor=principal.sub)
    return {"status": "sent", "message": message.as_dict(), "draft": draft}
