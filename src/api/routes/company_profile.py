"""Company capability profile used by tender bid/no-bid qualification."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from src.api.deps import (
    get_audit_service,
    get_company_profile_repository,
    require_roles,
)
from src.api.schemas import CompanyProfilePayload
from src.api.security import Principal, Role
from src.models.enums import AuditEventType
from src.models.orm import CompanyProfile
from src.repositories.tender_qualification_repository import CompanyProfileRepository
from src.services.audit_service import AuditService, AuditServiceError

__all__ = ["router"]

router = APIRouter(prefix="/company-profile", tags=["company-profile"])


def _profile_payload(profile: CompanyProfile) -> dict[str, Any]:
    return {
        "id": str(profile.id),
        "version": profile.version,
        "company_stage": profile.company_stage.value,
        "years_in_operation": profile.years_in_operation,
        "annual_revenue_eur": str(profile.annual_revenue_eur)
        if profile.annual_revenue_eur is not None
        else None,
        "max_contract_value_eur": str(profile.max_contract_value_eur)
        if profile.max_contract_value_eur is not None
        else None,
        "has_public_sector_references": profile.has_public_sector_references,
        "reference_count": profile.reference_count,
        "max_single_reference_eur": str(profile.max_single_reference_eur)
        if profile.max_single_reference_eur is not None
        else None,
        "certifications": list(profile.certifications or []),
        "target_regions": list(profile.target_regions or []),
        "core_product_categories": list(profile.core_product_categories or []),
        "can_use_subcontractors_or_consortium": profile.can_use_subcontractors_or_consortium,
        "capability_notes": profile.capability_notes,
        "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
        "updated_by": profile.updated_by,
    }


@router.get("")
async def get_company_profile(
    repository: CompanyProfileRepository = Depends(get_company_profile_repository),
    principal: Principal = Depends(require_roles(Role.SALES, Role.VIEWER, Role.APPROVER, Role.ADMIN)),
) -> dict[str, Any]:
    """Return the active capability profile and supplier category coverage."""

    profile = await repository.get()
    return {
        "profile": _profile_payload(profile),
        "supplier_category_counts": await repository.supplier_category_counts(),
    }


@router.put("")
async def update_company_profile(
    payload: CompanyProfilePayload,
    repository: CompanyProfileRepository = Depends(get_company_profile_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, Any]:
    """Update the single-tenant capability profile and bump its version.

    A version bump invalidates every stored qualification, so the dashboard can
    then call ``POST /tenders/qualify-batch`` to refresh fit scores.
    """

    previous = await repository.get()
    values = payload.model_dump()
    changed = {
        key: {"from": getattr(previous, key), "to": value}
        for key, value in values.items()
        if getattr(previous, key) != value
    }
    try:
        updated = await repository.update(values, updated_by=principal.sub)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"company profile could not be updated: {exc}",
        ) from exc
    try:
        await audit.append(
            event_type=AuditEventType.SYSTEM_COMPANY_PROFILE_UPDATED,
            actor=principal.sub,
            entity_type="company_profile",
            entity_id=str(updated.id),
            payload={
                "previous_version": previous.version,
                "version": updated.version,
                "changed_fields": sorted(changed),
            },
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"audit log unavailable: {exc}",
        ) from exc
    return {
        "profile": _profile_payload(updated),
        "invalidated_qualifications": True,
    }
