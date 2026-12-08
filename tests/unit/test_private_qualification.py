"""Deterministic private-sector qualification scoring."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from src.models.enums import CompanyStage, PrivateFitVerdict
from src.models.orm import CompanyProfile
from src.services.private_qualification import (
    PrivateFitSignals,
    evaluate_private_fit,
)

TODAY = date(2026, 3, 1)


def profile(**overrides: object) -> CompanyProfile:
    values: dict[str, object] = {
        "id": UUID("00000000-0000-4000-8000-000000000023"),
        "version": 2,
        "company_stage": CompanyStage.ESTABLISHED,
        "years_in_operation": 8,
        "annual_revenue_eur": Decimal("5000000.00"),
        "max_contract_value_eur": Decimal("250000.00"),
        "has_public_sector_references": True,
        "reference_count": 5,
        "certifications": ["ISO 9001"],
        "target_regions": ["BY", "DE"],
        "core_product_categories": ["waste_bags", "cleaning_reinigung"],
        "can_use_subcontractors_or_consortium": True,
        "updated_at": datetime(2026, 3, 1, tzinfo=UTC),
        "updated_by": "test",
    }
    values.update(overrides)
    return CompanyProfile(**values)


def strong_lead(**overrides: object) -> PrivateFitSignals:
    values: dict[str, object] = {
        "record_type": "private_rfp",
        "company_type": "hospitality_healthcare",
        "cpv_categories": ("waste_bags",),
        "cpv_codes": ("19640000-4",),
        "matched_keywords": ("müllsäcke",),
        "title": "Müllsäcke für Klinikstandorte",
        "description": "Ausschreibung für Müllsäcke und Hygieneartikel.",
        "bundesland": "Bayern",
        "country": "DE",
        "contact_email": "einkauf@klinik.example",
        "contact_phone": None,
        "portal_registration_url": "https://klinik.example/lieferantenportal",
        "website": "https://klinik.example",
        "deadline_date": TODAY + timedelta(days=30),
        "estimated_volume_net": Decimal("120000.00"),
    }
    values.update(overrides)
    return PrivateFitSignals(**values)


def test_strong_lead_reaches_pursue_with_reasons() -> None:
    evaluation = evaluate_private_fit(strong_lead(), profile(), today=TODAY)

    assert evaluation.score == 10
    assert evaluation.verdict is PrivateFitVerdict.PURSUE
    codes = {item["code"] for item in evaluation.fit_reasons}
    assert {
        "cpv_category_match",
        "cpv_code_match",
        "keyword_match",
        "contact_channel",
        "region_match",
        "volume_within_capacity",
        "buyer_type_fit",
        "open_private_rfp",
    } <= codes
    assert "waste_bags" in evaluation.matched_categories
    assert evaluation.matched_codes == ("19640000-4",)
    assert evaluation.summary.startswith("Worth pursuing (10/10)")


def test_mismatched_category_without_contact_needs_review() -> None:
    signals = strong_lead(
        record_type="corporate_buyer_portal",
        company_type="other",
        cpv_categories=("cleaning_reinigung",),
        cpv_codes=(),
        matched_keywords=(),
        title="Objektbetreuung",
        description="Allgemeine Objektbetreuung für Gebäude.",
        contact_email=None,
        portal_registration_url=None,
        bundesland=None,
        estimated_volume_net=None,
        deadline_date=None,
    )
    evaluation = evaluate_private_fit(
        signals,
        profile(company_stage=CompanyStage.STARTUP, version=3),
        today=TODAY,
    )

    assert evaluation.verdict is PrivateFitVerdict.REVIEW
    assert 4 <= evaluation.score <= 6
    risk_codes = {item["code"] for item in evaluation.risk_flags}
    assert {"no_contact_channel", "company_type_unclear", "volume_unknown"} <= risk_codes


def test_unsuitable_category_and_passed_deadline_force_skip() -> None:
    signals = strong_lead(
        record_type="private_supplier",
        company_type="manufacturer",
        cpv_categories=("ppe_safety",),
        cpv_codes=("18100000-0",),
        matched_keywords=(),
        title="Persönliche Schutzausrüstung",
        description="Lieferung von Schutzausrüstung für Industriestandorte.",
        bundesland="Hamburg",
        deadline_date=TODAY - timedelta(days=2),
        estimated_volume_net=Decimal("500000.00"),
    )
    evaluation = evaluate_private_fit(
        signals,
        profile(
            company_stage=CompanyStage.STARTUP,
            target_regions=["BY"],
            max_contract_value_eur=Decimal("100000.00"),
        ),
        today=TODAY,
    )

    assert evaluation.verdict is PrivateFitVerdict.SKIP
    assert evaluation.score <= 3
    risk_codes = {item["code"] for item in evaluation.risk_flags}
    assert {
        "cpv_mismatch",
        "deadline_passed",
        "volume_above_capacity",
        "outside_target_region",
    } <= risk_codes


def test_keyword_match_without_cpv_is_recognised() -> None:
    signals = strong_lead(
        cpv_categories=(),
        cpv_codes=(),
        matched_keywords=("toilettenpapier",),
        title="Toilettenpapier und Hygienepapier",
        description="Lieferung von Toilettenpapier für Bürogebäude.",
    )
    evaluation = evaluate_private_fit(signals, profile(), today=TODAY)

    codes = {item["code"] for item in evaluation.fit_reasons}
    assert "keyword_category_match" in codes
    assert evaluation.verdict is PrivateFitVerdict.PURSUE


def test_missing_commercial_signal_caps_a_match_at_review() -> None:
    signals = strong_lead(
        record_type="corporate_buyer_portal",
        deadline_date=None,
        estimated_volume_net=None,
    )
    evaluation = evaluate_private_fit(signals, profile(), today=TODAY)

    assert evaluation.verdict is PrivateFitVerdict.REVIEW
    assert evaluation.score <= 6
    risk_codes = {item["code"] for item in evaluation.risk_flags}
    assert "no_commercial_signal" in risk_codes


def test_missing_contact_caps_the_score() -> None:
    signals = strong_lead(
        contact_email=None,
        contact_phone=None,
        portal_registration_url=None,
    )
    evaluation = evaluate_private_fit(signals, profile(), today=TODAY)

    assert evaluation.verdict is PrivateFitVerdict.REVIEW
    assert evaluation.score <= 4
    risk_codes = {item["code"] for item in evaluation.risk_flags}
    assert "no_contact_channel" in risk_codes


def test_fingerprint_is_stable_and_profile_version_sensitive() -> None:
    first = evaluate_private_fit(strong_lead(), profile(), today=TODAY)
    second = evaluate_private_fit(strong_lead(), profile(), today=TODAY)
    bumped = evaluate_private_fit(strong_lead(), profile(version=3), today=TODAY)

    assert first.fingerprint == second.fingerprint
    assert first.fingerprint != bumped.fingerprint
    assert first.profile_version == 2
    assert bumped.profile_version == 3
