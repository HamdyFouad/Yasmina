"""Persistence for the company capability profile and tender qualifications."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.enums import (
    AnalysisMode,
    CompanyStage,
    DocumentAccessStatus,
    QualificationVerdict,
)
from src.models.orm import (
    CompanyProfile,
    Supplier,
    TenderDocument,
    TenderQualification,
)
from src.models.orm import (
    Tender as TenderORM,
)

__all__ = [
    "CompanyProfileRepository",
    "TenderQualificationRepository",
    "document_dict",
    "qualification_dict",
]

DEFAULT_PROFILE_ID = UUID("00000000-0000-4000-8000-000000000023")
DEFAULT_CORE_CATEGORIES = (
    "toilet_paper",
    "paper_towels",
    "hygiene_paper",
    "napkins",
    "waste_bags",
)


def document_dict(row: TenderDocument) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "tender_id": str(row.tender_id),
        "parent_document_id": str(row.parent_document_id) if row.parent_document_id else None,
        "filename": row.filename,
        "mime_type": row.mime_type,
        "byte_size": row.byte_size,
        "sha256": row.sha256,
        "source": row.source.value,
        "document_group": row.document_group.value,
        "relative_path": row.relative_path,
        "clamav_status": row.clamav_status.value,
        "extraction_status": row.extraction_status.value,
        "extraction_metadata": row.extraction_metadata or {},
        "extraction_error": row.extraction_error,
        "has_extracted_text": bool(row.extracted_text),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def qualification_dict(row: TenderQualification | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row.id),
        "tender_id": str(row.tender_id),
        "profile_version": row.profile_version,
        "documents_hash": row.documents_hash,
        "fit_score": row.fit_score,
        "verdict": row.verdict.value,
        "hard_blockers": row.hard_blockers or [],
        "soft_risks": row.soft_risks or [],
        "strengths": row.strengths or [],
        "extracted_requirements": row.extracted_requirements or {},
        "matched_supplier_count": row.matched_supplier_count,
        "summary": row.summary,
        "analysis_mode": row.analysis_mode.value,
        "evaluated_at": row.evaluated_at.isoformat() if row.evaluated_at else None,
    }


class CompanyProfileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self) -> CompanyProfile:
        row = (
            (
                await self.session.execute(
                    select(CompanyProfile).order_by(CompanyProfile.version.desc()).limit(1)
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            row = CompanyProfile(
                id=DEFAULT_PROFILE_ID,
                version=1,
                company_stage=CompanyStage.STARTUP,
                target_regions=["DE"],
                core_product_categories=list(DEFAULT_CORE_CATEGORIES),
                capability_notes=(
                    "New German trading company with strong EU hygiene paper manufacturer "
                    "network; no direct public-sector references yet."
                ),
                updated_by="system:default",
            )
            self.session.add(row)
            await self.session.commit()
            await self.session.refresh(row)
        return row

    async def update(self, values: dict[str, Any], *, updated_by: str) -> CompanyProfile:
        row = await self.get()
        for key, value in values.items():
            if hasattr(row, key) and key not in {"id", "version", "updated_at"}:
                setattr(row, key, value)
        row.version += 1
        row.updated_by = updated_by
        row.updated_at = datetime.now(UTC)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def supplier_category_counts(self) -> dict[str, int]:
        rows = (
            (
                await self.session.execute(
                    text(
                        "SELECT category, count(*)::int AS count FROM suppliers "
                        "CROSS JOIN LATERAL unnest(product_categories) AS category "
                        "WHERE is_active = true GROUP BY category"
                    )
                )
            )
            .mappings()
            .all()
        )
        return {str(row["category"]): int(row["count"]) for row in rows}

    async def supplier_match_count(self, categories: list[str]) -> int:
        if not categories:
            return 0
        normalized = [category.casefold() for category in categories if category]
        if not normalized:
            return 0
        count = (
            await self.session.execute(
                select(func.count(func.distinct(Supplier.id))).where(
                    Supplier.is_active.is_(True),
                    Supplier.product_categories.overlap(normalized),
                )
            )
        ).scalar_one()
        return int(count)


class TenderQualificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def documents(self, tender_id: UUID) -> list[TenderDocument]:
        return list(
            (
                await self.session.execute(
                    select(TenderDocument)
                    .where(TenderDocument.tender_id == tender_id)
                    .order_by(TenderDocument.created_at, TenderDocument.filename)
                )
            )
            .scalars()
            .all()
        )

    async def get(self, tender_id: UUID) -> TenderQualification | None:
        return (
            (
                await self.session.execute(
                    select(TenderQualification).where(TenderQualification.tender_id == tender_id)
                )
            )
            .scalars()
            .first()
        )

    async def upsert(
        self,
        tender_id: UUID,
        *,
        profile_version: int,
        documents_hash: str,
        fit_score: int,
        verdict: QualificationVerdict,
        hard_blockers: list[dict[str, Any]],
        soft_risks: list[dict[str, Any]],
        strengths: list[dict[str, Any]],
        extracted_requirements: dict[str, Any],
        matched_supplier_count: int,
        summary: str,
        analysis_mode: AnalysisMode,
    ) -> TenderQualification:
        row = await self.get(tender_id)
        if row is None:
            row = TenderQualification(tender_id=tender_id)
            self.session.add(row)
        row.profile_version = profile_version
        row.documents_hash = documents_hash
        row.fit_score = fit_score
        row.verdict = verdict
        row.hard_blockers = hard_blockers
        row.soft_risks = soft_risks
        row.strengths = strengths
        row.extracted_requirements = extracted_requirements
        row.matched_supplier_count = matched_supplier_count
        row.summary = summary
        row.analysis_mode = analysis_mode
        row.evaluated_at = datetime.now(UTC)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def mark_access_status(self, tender_id: UUID, status: DocumentAccessStatus) -> None:
        tender = await self.session.get(TenderORM, tender_id)
        if tender is not None:
            tender.document_access_status = status
            await self.session.commit()

    async def set_document_access(self, tender_id: UUID, status: DocumentAccessStatus) -> None:
        await self.mark_access_status(tender_id, status)

    async def list_scored(self, *, limit: int = 100) -> list[TenderQualification]:
        return list(
            (
                await self.session.execute(
                    select(TenderQualification).order_by(TenderQualification.evaluated_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
