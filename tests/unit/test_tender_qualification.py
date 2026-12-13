"""Deterministic tender qualification heuristics and LLM guardrails."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from src.config import Settings
from src.models.enums import (
    AnalysisMode,
    CompanyStage,
    ProcurementProcedure,
    QualificationVerdict,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.orm import CompanyProfile, TenderQualification
from src.models.schemas import Tender, TenderItem
from src.repositories.tender_repository import StoredTender
from src.services.tender_qualification import (
    TenderQualificationService,
    apply_guardrails,
    extract_requirements,
    score_requirements,
)

NOW = datetime.now(UTC)
REFERENCE_TEXT = (
    "Eignung: Der Bieter muss mindestens 3 vergleichbare öffentliche Referenzen nachweisen. "
    "Der Jahresumsatz muss mindestens 2 Mio. EUR betragen. "
    "Eine Zertifizierung nach ISO 9001 ist zwingend erforderlich."
)


def make_profile(stage: CompanyStage = CompanyStage.STARTUP) -> CompanyProfile:
    established = stage is CompanyStage.ESTABLISHED
    return CompanyProfile(
        version=3,
        company_stage=stage,
        years_in_operation=8 if established else 0,
        annual_revenue_eur=Decimal("5000000.00") if established else None,
        max_contract_value_eur=Decimal("2500000.00"),
        has_public_sector_references=established,
        reference_count=5 if established else 0,
        certifications=["ISO 9001"] if established else [],
        target_regions=["DE"],
        core_product_categories=[
            "toilet_paper",
            "paper_towels",
            "hygiene_paper",
            "napkins",
            "waste_bags",
        ],
        can_use_subcontractors_or_consortium=True,
        capability_notes="test profile",
    )


def make_tender() -> Tender:
    return Tender(
        tender_number="QUAL-2026-001",
        title="Lieferung von Hygienepapier und Toilettenpapier",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.PORTAL,
        submission_deadline=NOW + timedelta(days=21),
        description=REFERENCE_TEXT,
        items=[
            TenderItem(
                position_number="1",
                short_text="Toilettenpapier 3-lagig",
                quantity=Decimal("1000"),
                unit=UnitOfMeasure.PACK,
            )
        ],
    )


def test_startup_is_hard_blocked_on_reference_heavy_tender() -> None:
    profile = make_profile(CompanyStage.STARTUP)
    stored = StoredTender(tender=make_tender())
    requirements = extract_requirements(stored, profile)

    assert requirements["reference_required"] is True
    assert requirements["min_reference_count"] == 3
    assert requirements["reference_scope"] == "public"
    assert requirements["min_turnover_eur"] == 2_000_000.0
    assert requirements["required_certifications"] == ["iso 9001"]
    assert requirements["matched_categories"] == ["toilet_paper", "hygiene_paper"]

    result = score_requirements(
        requirements=requirements,
        profile=profile,
        matched_supplier_count=12,
        has_documents=True,
        gated=False,
    )

    codes = {blocker["code"] for blocker in result.hard_blockers}
    assert "hard_references_not_met" in codes
    assert "hard_missing_certification_iso_9001" in codes
    assert result.fit_score <= 4
    assert result.verdict is QualificationVerdict.SKIP
    assert all(blocker["severity"] == "hard" for blocker in result.hard_blockers)


def test_established_profile_scores_reference_heavy_tender_highly() -> None:
    profile = make_profile(CompanyStage.ESTABLISHED)
    stored = StoredTender(tender=make_tender())
    requirements = extract_requirements(stored, profile)

    result = score_requirements(
        requirements=requirements,
        profile=profile,
        matched_supplier_count=12,
        has_documents=True,
        gated=False,
    )

    assert result.hard_blockers == []
    assert result.fit_score >= 8
    assert result.verdict is QualificationVerdict.RECOMMENDED
    codes = {strength["code"] for strength in result.strengths}
    assert "references_met" in codes
    assert "turnover_met" in codes
    assert "certifications_met" in codes


def test_gated_documents_force_needs_documents() -> None:
    profile = make_profile(CompanyStage.ESTABLISHED)
    stored = StoredTender(tender=make_tender())
    requirements = extract_requirements(stored, profile)

    result = score_requirements(
        requirements=requirements,
        profile=profile,
        matched_supplier_count=12,
        has_documents=False,
        gated=True,
    )

    assert result.verdict is QualificationVerdict.NEEDS_DOCUMENTS
    assert result.fit_score <= 4


def test_llm_cannot_bypass_hard_blockers_or_gated_documents() -> None:
    hard = [
        {
            "code": "hard_references_not_met",
            "label": "Mandatory reference requirement not met",
            "detail": "No references.",
            "evidence": None,
        }
    ]
    score, verdict = apply_guardrails(
        heuristic_score=3,
        hard_blockers=hard,
        gated=False,
        matched_categories=["hygiene_paper"],
        llm_score=10,
    )
    assert score <= 4
    assert verdict is QualificationVerdict.SKIP

    score, verdict = apply_guardrails(
        heuristic_score=3,
        hard_blockers=[],
        gated=True,
        matched_categories=["hygiene_paper"],
        llm_score=10,
    )
    assert score <= 4
    assert verdict is QualificationVerdict.NEEDS_DOCUMENTS


def test_missing_category_caps_llm_score() -> None:
    score, verdict = apply_guardrails(
        heuristic_score=4,
        hard_blockers=[],
        gated=False,
        matched_categories=[],
        llm_score=10,
    )
    assert score == 4
    assert verdict is QualificationVerdict.SKIP


def test_llm_can_lower_but_not_raise_the_deterministic_score() -> None:
    score, verdict = apply_guardrails(
        heuristic_score=9,
        hard_blockers=[],
        gated=False,
        matched_categories=["hygiene_paper"],
        llm_score=6,
    )
    assert score == 6
    assert verdict is QualificationVerdict.CONSIDER

    score, verdict = apply_guardrails(
        heuristic_score=6,
        hard_blockers=[],
        gated=False,
        matched_categories=["hygiene_paper"],
        llm_score=10,
    )
    assert score == 6
    assert verdict is QualificationVerdict.CONSIDER


def test_unrelated_tender_is_skipped() -> None:
    tender = make_tender().model_copy(
        update={
            "title": "Neubau einer Turnhalle",
            "description": "Bauleistung einschließlich Rohbau und Dachdeckung.",
            "items": [],
        }
    )
    profile = make_profile(CompanyStage.STARTUP)
    requirements = extract_requirements(StoredTender(tender=tender), profile)
    result = score_requirements(
        requirements=requirements,
        profile=profile,
        matched_supplier_count=0,
        has_documents=False,
        gated=False,
    )
    assert result.fit_score <= 4
    assert result.verdict is QualificationVerdict.SKIP
    assert any(risk["code"] == "category_mismatch" for risk in result.soft_risks)


class _FakeTenderRepository:
    def __init__(self, stored: StoredTender) -> None:
        self.stored = stored

    async def get(self, tender_id):  # type: ignore[no-untyped-def]
        return self.stored


class _FakeProfileRepository:
    def __init__(self, profile: CompanyProfile) -> None:
        self.profile = profile

    async def get(self) -> CompanyProfile:
        return self.profile

    async def supplier_match_count(self, categories: list[str]) -> int:
        return 12 if categories else 0


class _FakeQualificationRepository:
    def __init__(self) -> None:
        self.saved: dict[str, object] | None = None

    async def documents(self, tender_id):  # type: ignore[no-untyped-def]
        return []

    async def get(self, tender_id):  # type: ignore[no-untyped-def]
        return None

    async def upsert(self, tender_id, **kwargs):  # type: ignore[no-untyped-def]
        self.saved = kwargs
        return TenderQualification(
            tender_id=tender_id,
            profile_version=kwargs["profile_version"],
            documents_hash=kwargs["documents_hash"],
            fit_score=kwargs["fit_score"],
            verdict=kwargs["verdict"],
            hard_blockers=kwargs["hard_blockers"],
            soft_risks=kwargs["soft_risks"],
            strengths=kwargs["strengths"],
            extracted_requirements=kwargs["extracted_requirements"],
            matched_supplier_count=kwargs["matched_supplier_count"],
            summary=kwargs["summary"],
            analysis_mode=kwargs["analysis_mode"],
        )


class _FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def append(self, **kwargs):  # type: ignore[no-untyped-def]
        self.events.append(kwargs)


class _OptimisticLLM:
    """A mocked DeepSeek client that tries to override a hard blocker."""

    def __init__(self) -> None:
        self.called = False

    def assess_tender_qualification(self, **kwargs):  # type: ignore[no-untyped-def]
        self.called = True
        return {
            "fit_score": 10,
            "verdict": "RECOMMENDED",
            "summary": "Excellent match according to the model.",
            "hard_blockers": [],
            "soft_risks": [],
            "strengths": [
                {
                    "code": "model_optimism",
                    "label": "Model optimism",
                    "detail": "The model believes this is a strong fit.",
                    "evidence": None,
                }
            ],
        }


def test_cpv_registry_category_matches_bid_fit_profile() -> None:
    profile = make_profile(CompanyStage.ESTABLISHED)
    profile.core_product_categories = ["waste_bags"]
    tender = make_tender().model_copy(update={"cpv_codes": ["19640000-4"], "description": None})
    requirements = extract_requirements(StoredTender(tender=tender), profile)

    assert "waste_bags" in requirements["tender_categories"]
    assert requirements["matched_categories"] == ["waste_bags"]


async def test_mocked_llm_cannot_override_deterministic_hard_blocker() -> None:
    profile = make_profile(CompanyStage.STARTUP)
    stored = StoredTender(tender=make_tender())
    llm = _OptimisticLLM()
    service = TenderQualificationService(
        session=object(),  # type: ignore[arg-type]
        settings=Settings(_env_file=None, deepseek_api_key=None),
        llm=llm,
        audit=_FakeAudit(),  # type: ignore[arg-type]
    )
    service.tender_repository = _FakeTenderRepository(stored)  # type: ignore[assignment]
    service.profile_repository = _FakeProfileRepository(profile)  # type: ignore[assignment]
    service.repository = _FakeQualificationRepository()  # type: ignore[assignment]

    result = await service.evaluate(stored.tender.id, actor="tester", use_llm=True)

    assert llm.called is True
    assert result.qualification.fit_score <= 4
    assert result.qualification.verdict is QualificationVerdict.SKIP
    assert result.qualification.analysis_mode is AnalysisMode.DEEPSEEK_LLM
    assert any(blocker["code"] == "hard_references_not_met" for blocker in result.qualification.hard_blockers)
    assert "force SKIP" in result.qualification.summary


async def test_batch_qualification_skips_tenders_outside_the_sales_owner_scope() -> None:
    owned = StoredTender(tender=make_tender().model_copy(update={"owner": "sales-a"}))
    foreign = StoredTender(tender=make_tender().model_copy(update={"owner": "sales-b"}))
    qualification = SimpleNamespace(
        id=uuid4(),
        tender_id=owned.tender.id,
        profile_version=3,
        documents_hash="e3b0c442",
        fit_score=7,
        verdict=QualificationVerdict.CONSIDER,
        hard_blockers=[],
        soft_risks=[],
        strengths=[],
        extracted_requirements={},
        matched_supplier_count=1,
        summary="ok",
        analysis_mode=AnalysisMode.HEURISTIC_FALLBACK,
        evaluated_at=NOW,
    )

    class _BatchRepository:
        def __init__(self) -> None:
            self.owners: list[str | None] = []

        async def get(self, tender_id):  # type: ignore[no-untyped-def]
            return owned if tender_id == owned.tender.id else None

        async def list_tenders(self, *, owner=None, limit=50):  # type: ignore[no-untyped-def]
            self.owners.append(owner)
            return [owned, foreign]

    repository = _BatchRepository()
    service = TenderQualificationService(
        session=object(),  # type: ignore[arg-type]
        settings=Settings(_env_file=None, deepseek_api_key=None),
        audit=_FakeAudit(),  # type: ignore[arg-type]
    )
    service.tender_repository = repository  # type: ignore[assignment]

    async def fake_evaluate(tender_id, *, actor, force=False, use_llm=None):  # type: ignore[no-untyped-def]
        assert tender_id == owned.tender.id
        assert actor == "sales-a"
        return SimpleNamespace(created=True, cached=False, qualification=qualification)

    service.evaluate = fake_evaluate  # type: ignore[method-assign]

    result = await service.evaluate_batch(actor="sales-a", owner="sales-a", limit=10)

    assert repository.owners == ["sales-a"]
    assert result["evaluated"] == 1
    assert result["created"] == 1
    assert result["errors"] == [{"tender_id": str(foreign.tender.id), "error": "tender is not accessible"}]
