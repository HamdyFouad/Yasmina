"""Deterministic Go/No-Go qualification for private-sector leads.

The scorer mirrors Yasmina's tender qualification conventions: a reproducible
1-10 fit score, a clear recommendation and explicit reasons/risks. It never uses
an LLM — only the persisted lead, the CPV registry and the company profile.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from src.models.enums import CompanyStage, PrivateFitVerdict
from src.models.orm import CompanyProfile
from src.services.cpv_registry import CPV_CATEGORIES, CPV_CATEGORY_BY_SLUG, CpvCategory

__all__ = [
    "BUNDESLAND_CODES",
    "PrivateFitEvaluation",
    "PrivateFitSignals",
    "evaluate_private_fit",
]

BUNDESLAND_CODES: dict[str, str] = {
    "baden-württemberg": "BW",
    "baden-wuerttemberg": "BW",
    "bayern": "BY",
    "berlin": "BE",
    "brandenburg": "BB",
    "bremen": "HB",
    "hamburg": "HH",
    "hessen": "HE",
    "mecklenburg-vorpommern": "MV",
    "mecklenburg-vorpommern ": "MV",
    "niedersachsen": "NI",
    "nordrhein-westfalen": "NW",
    "nordrhein westfalen": "NW",
    "rheinland-pfalz": "RP",
    "rheinland pfalz": "RP",
    "saarland": "SL",
    "sachsen": "SN",
    "sachsen-anhalt": "ST",
    "sachsen anhalt": "ST",
    "schleswig-holstein": "SH",
    "schleswig holstein": "SH",
    "thüringen": "TH",
    "thueringen": "TH",
}

# Supplier-directory slugs and historical profile slugs map onto the seven CPV
# product families used by private discovery.
_CATEGORY_ALIASES: dict[str, str] = {
    "toilet_paper": "cleaning_reinigung",
    "paper_towels": "cleaning_reinigung",
    "hygiene_paper": "cleaning_reinigung",
    "napkins": "cleaning_reinigung",
    "facial_tissues": "cleaning_reinigung",
    "tissue_reels": "cleaning_reinigung",
    "cleaning_chemicals": "cleaning_reinigung",
    "cleaning_products": "cleaning_reinigung",
    "hygiene_products": "cleaning_reinigung",
    "gloves": "ppe_safety",
    "protective_gloves": "ppe_safety",
    "nitrile_gloves": "ppe_safety",
    "bin_liners": "waste_bags",
    "garbage_bags": "waste_bags",
    "films": "films_packaging",
    "stretch_film": "films_packaging",
    "packaging": "films_packaging",
    "tape": "tapes_strapping_ropes",
    "strapping": "tapes_strapping_ropes",
    "tarpaulins": "tarpaulins_nets_construction",
}

_BUYER_TYPES = {
    "private_enterprise",
    "hospitality_healthcare",
    "facility_service",
    "b2b_marketplace",
}
_SUPPLY_TYPES = {"manufacturer", "wholesaler"}
_DEMAND_TYPES = {"private_rfp", "corporate_buyer_portal"}


@dataclass(frozen=True, slots=True)
class PrivateFitSignals:
    """The persisted lead fields that influence the deterministic score."""

    record_type: str
    company_type: str
    cpv_categories: Sequence[str] = field(default_factory=tuple)
    cpv_codes: Sequence[str] = field(default_factory=tuple)
    matched_keywords: Sequence[str] = field(default_factory=tuple)
    title: str | None = None
    description: str | None = None
    bundesland: str | None = None
    country: str = "DE"
    contact_email: str | None = None
    contact_phone: str | None = None
    portal_registration_url: str | None = None
    website: str | None = None
    deadline_date: date | None = None
    estimated_volume_net: Decimal | None = None


@dataclass(frozen=True, slots=True)
class PrivateFitEvaluation:
    score: int
    verdict: PrivateFitVerdict
    fit_reasons: tuple[dict[str, str], ...]
    risk_flags: tuple[dict[str, str], ...]
    summary: str
    matched_categories: tuple[str, ...]
    matched_codes: tuple[str, ...]
    matched_keywords: tuple[str, ...]
    deadline_days: int | None
    fingerprint: str
    profile_version: int
    evaluated_at: datetime

    def as_json(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "verdict": self.verdict.value,
            "fit_reasons": [dict(item) for item in self.fit_reasons],
            "risk_flags": [dict(item) for item in self.risk_flags],
            "summary": self.summary,
            "profile_version": self.profile_version,
            "fingerprint": self.fingerprint,
            "evaluated_at": self.evaluated_at.isoformat(),
            "signals": {
                "matched_categories": list(self.matched_categories),
                "matched_codes": list(self.matched_codes),
                "matched_keywords": list(self.matched_keywords),
                "deadline_days": self.deadline_days,
            },
        }


def _category_for_slug(value: str) -> str | None:
    slug = re.sub(r"[^a-z0-9]+", "_", value.strip().casefold()).strip("_")
    if not slug:
        return None
    if slug in CPV_CATEGORY_BY_SLUG:
        return slug
    return _CATEGORY_ALIASES.get(slug)


def _categories_for_codes(codes: Sequence[str]) -> tuple[str, ...]:
    found: dict[str, None] = {}
    for raw in codes:
        base = re.sub(r"[^0-9]", "", str(raw))[:8]
        if not base:
            continue
        for category in CPV_CATEGORIES:
            if any(base.startswith(prefix) for prefix in category.matching_prefixes if prefix):
                found[category.slug] = None
                break
    return tuple(found)


def _category_keywords(categories: Sequence[str]) -> dict[str, tuple[str, ...]]:
    keywords: dict[str, tuple[str, ...]] = {}
    for slug in categories:
        category = CPV_CATEGORY_BY_SLUG.get(slug)
        if category is None:
            continue
        keywords[slug] = tuple(
            dict.fromkeys(
                term.casefold()
                for term in (*category.keywords, *category.search_terms)
                if term and len(term.strip()) >= 4
            )
        )
    return keywords


def _keyword_hits(
    text: str,
    categories: dict[str, tuple[str, ...]],
) -> tuple[dict[str, None], dict[str, None]]:
    hits: dict[str, None] = {}
    hit_categories: dict[str, None] = {}
    for slug, keywords in categories.items():
        for keyword in keywords:
            if keyword in text:
                hits[keyword] = None
                hit_categories[slug] = None
                break
    return hits, hit_categories


def _category_labels(slugs: Sequence[str]) -> list[str]:
    labels: list[str] = []
    for slug in slugs:
        category: CpvCategory | None = CPV_CATEGORY_BY_SLUG.get(slug)
        labels.append(category.label_en if category is not None else slug.replace("_", " "))
    return labels


def _reason(code: str, label: str, detail: str) -> dict[str, str]:
    return {"code": code, "label": label, "detail": detail}


def _fingerprint(signals: PrivateFitSignals, profile: CompanyProfile) -> str:
    payload = {
        "profile_version": profile.version,
        "profile": {
            "company_stage": profile.company_stage.value,
            "annual_revenue_eur": str(profile.annual_revenue_eur),
            "max_contract_value_eur": str(profile.max_contract_value_eur),
            "certifications": list(profile.certifications or ()),
            "target_regions": list(profile.target_regions or ()),
            "core_product_categories": list(profile.core_product_categories or ()),
            "has_public_sector_references": profile.has_public_sector_references,
        },
        "lead": {
            "record_type": signals.record_type,
            "company_type": signals.company_type,
            "cpv_categories": list(signals.cpv_categories),
            "cpv_codes": list(signals.cpv_codes),
            "matched_keywords": list(signals.matched_keywords),
            "title": signals.title,
            "description": signals.description,
            "bundesland": signals.bundesland,
            "country": signals.country,
            "contact_email": signals.contact_email,
            "contact_phone": signals.contact_phone,
            "portal_registration_url": signals.portal_registration_url,
            "website": signals.website,
            "deadline_date": signals.deadline_date.isoformat() if signals.deadline_date else None,
            "estimated_volume_net": str(signals.estimated_volume_net),
        },
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _summary(
    score: int,
    verdict: PrivateFitVerdict,
    reasons: Sequence[dict[str, str]],
    risks: Sequence[dict[str, str]],
) -> str:
    reason_labels = [item["label"] for item in reasons[:2]]
    risk_labels = [item["label"] for item in risks[:2]]
    if verdict is PrivateFitVerdict.PURSUE:
        basis = "; ".join(reason_labels) or "a clear profile match"
        suffix = f" Watch: {', '.join(risk_labels)}." if risk_labels else ""
        return f"Worth pursuing ({score}/10): {basis}.{suffix}".strip()
    if verdict is PrivateFitVerdict.REVIEW:
        basis = "; ".join(reason_labels) or "limited fit signals"
        risk = f" Open questions: {', '.join(risk_labels)}." if risk_labels else ""
        return f"Needs review ({score}/10): {basis}.{risk}".strip()
    basis = "; ".join(risk_labels) or "no overlap with the company profile"
    return f"Low fit ({score}/10): {basis}."


def evaluate_private_fit(
    signals: PrivateFitSignals,
    profile: CompanyProfile,
    *,
    today: date | None = None,
) -> PrivateFitEvaluation:
    """Score one private lead against the company profile (1 = poor, 10 = ideal)."""

    now = datetime.now(UTC)
    current = today or now.date()
    reasons: list[dict[str, str]] = []
    risks: list[dict[str, str]] = []

    profile_categories: dict[str, None] = {}
    for value in profile.core_product_categories or ():
        canonical = _category_for_slug(value)
        if canonical is not None:
            profile_categories[canonical] = None
    record_categories: dict[str, None] = {}
    for value in signals.cpv_categories or ():
        canonical = _category_for_slug(str(value))
        if canonical is not None:
            record_categories[canonical] = None
    code_categories = _categories_for_codes(signals.cpv_codes or ())
    record_categories.update(dict.fromkeys(code_categories))

    matched = [slug for slug in record_categories if slug in profile_categories]
    text = " ".join(
        part
        for part in (
            signals.title,
            signals.description,
            *[str(value) for value in signals.matched_keywords or ()],
        )
        if part
    )[:20_000]
    needle = text.casefold()
    keywords, keyword_categories = _keyword_hits(
        needle,
        _category_keywords(tuple(profile_categories)),
    )
    keyword_only = [slug for slug in keyword_categories if slug not in matched]
    matched_categories = tuple(dict.fromkeys([*matched, *keyword_only]))
    matched_codes = tuple(
        str(code)
        for code in signals.cpv_codes or ()
        if any(
            re.sub(r"[^0-9]", "", str(code))[:8].startswith(prefix)
            for slug in matched
            if slug in CPV_CATEGORY_BY_SLUG
            for prefix in CPV_CATEGORY_BY_SLUG[slug].matching_prefixes
        )
    )

    score = 4
    if matched:
        labels = ", ".join(_category_labels(matched))
        score += 3
        reasons.append(
            _reason(
                "cpv_category_match",
                "Core CPV category match",
                f"The lead covers {labels}, which the company profile lists as a core category.",
            )
        )
    elif keyword_only:
        labels = ", ".join(_category_labels(keyword_only))
        score += 2
        reasons.append(
            _reason(
                "keyword_category_match",
                "Product keyword match",
                f"The lead text mentions products from {labels} without a matching CPV code.",
            )
        )
    elif record_categories:
        score -= 1
        risks.append(
            _reason(
                "cpv_mismatch",
                "No core CPV category match",
                f"The lead lists {', '.join(sorted(record_categories))}, outside the company profile.",
            )
        )
    else:
        score -= 2
        risks.append(
            _reason(
                "no_cpv_signal",
                "No CPV or product signal",
                "The lead has neither CPV categories nor recognisable product keywords.",
            )
        )

    if matched_codes:
        score += 1
        reasons.append(
            _reason(
                "cpv_code_match",
                "Exact CPV code in portfolio",
                f"Matched CPV code(s): {', '.join(matched_codes[:6])}.",
            )
        )
    if keywords:
        score += 1
        reasons.append(
            _reason(
                "keyword_match",
                "Product keywords detected",
                f"Matched keywords: {', '.join(list(keywords)[:8])}.",
            )
        )

    has_contact = bool(signals.contact_email or signals.contact_phone or signals.portal_registration_url)
    if has_contact:
        score += 1
        channel = (
            "a direct e-mail/phone contact"
            if signals.contact_email or signals.contact_phone
            else "a supplier-portal registration link"
        )
        reasons.append(
            _reason(
                "contact_channel",
                "Actionable contact channel",
                f"The lead exposes {channel}.",
            )
        )
    else:
        score -= 1
        risks.append(
            _reason(
                "no_contact_channel",
                "No actionable contact",
                "No e-mail, phone or portal registration link is stored for this lead.",
            )
        )

    targets = {str(value).strip().upper() for value in profile.target_regions or () if str(value).strip()}
    region_code = BUNDESLAND_CODES.get((signals.bundesland or "").strip().casefold())
    country = (signals.country or "DE").strip().upper()
    region_match = False
    if region_code or country:
        if country != "DE":
            region_match = country in targets
        elif region_code:
            region_match = region_code in targets or "DE" in targets
        elif "DE" in targets or not targets:
            region_match = "DE" in targets
    if region_match:
        score += 1
        reasons.append(
            _reason(
                "region_match",
                "Target region match",
                f"The lead is located in {signals.bundesland or country}, inside the profile's target regions.",
            )
        )
    elif targets and (region_code or country != "DE"):
        score -= 1
        risks.append(
            _reason(
                "outside_target_region",
                "Outside the target region",
                f"The lead is in {signals.bundesland or country}; profile targets {', '.join(sorted(targets))}.",
            )
        )
    elif not region_code:
        risks.append(
            _reason(
                "region_unknown",
                "Region not specified",
                "No Bundesland or country detail is stored for this lead.",
            )
        )

    max_contract = profile.max_contract_value_eur
    volume = signals.estimated_volume_net
    if volume is not None and max_contract is not None:
        if Decimal(volume) <= Decimal(max_contract):
            score += 1
            reasons.append(
                _reason(
                    "volume_within_capacity",
                    "Volume within capacity",
                    f"The estimated volume of {Decimal(volume):,.0f} EUR is within the profile's capacity cap.",
                )
            )
        else:
            score -= 1
            risks.append(
                _reason(
                    "volume_above_capacity",
                    "Volume above capacity",
                    f"The estimated volume of {Decimal(volume):,.0f} EUR exceeds the profile cap of {Decimal(max_contract):,.0f} EUR.",
                )
            )
    elif volume is None:
        risks.append(
            _reason(
                "volume_unknown",
                "Volume not specified",
                "No estimated contract volume is stored, so capacity cannot be verified.",
            )
        )

    company_type = signals.company_type
    record_type = signals.record_type
    if record_type in _DEMAND_TYPES and company_type in _BUYER_TYPES:
        score += 1
        reasons.append(
            _reason(
                "buyer_type_fit",
                "Buyer-side demand",
                f"A {company_type.replace('_', ' ')} lead matches the demand side of the portfolio.",
            )
        )
    elif record_type == "private_supplier" and company_type in _SUPPLY_TYPES:
        score += 1
        reasons.append(
            _reason(
                "supplier_type_fit",
                "Sourcing partner fit",
                f"A {company_type} lead is a relevant sourcing partner for the portfolio.",
            )
        )
    elif company_type == "other":
        score -= 1
        risks.append(
            _reason(
                "company_type_unclear",
                "Company type unclear",
                "The lead is classified as 'other', so its role in the supply chain is uncertain.",
            )
        )
    if record_type == "private_rfp":
        score += 1
        reasons.append(
            _reason(
                "open_private_rfp",
                "Open private RFP",
                "The record is an active private request for quotation, not only a buyer portal.",
            )
        )

    if profile.company_stage is CompanyStage.STARTUP:
        score -= 1
    elif profile.company_stage is CompanyStage.ESTABLISHED:
        score += 1

    deadline_days: int | None = None
    if signals.deadline_date is not None:
        deadline_days = (signals.deadline_date - current).days
        if deadline_days < 0:
            score = min(score, 3)
            risks.append(
                _reason(
                    "deadline_passed",
                    "Deadline already passed",
                    f"The stored deadline was {abs(deadline_days)} day(s) ago.",
                )
            )
        elif deadline_days <= 7:
            score -= 2
            risks.append(
                _reason(
                    "deadline_critical",
                    "Very short deadline",
                    f"Only {deadline_days} day(s) remain before the deadline.",
                )
            )
        elif deadline_days <= 14:
            score -= 1
            risks.append(
                _reason(
                    "deadline_tight",
                    "Tight deadline",
                    f"{deadline_days} day(s) remain before the deadline.",
                )
            )
        else:
            reasons.append(
                _reason(
                    "deadline_actionable",
                    "Actionable deadline",
                    f"{deadline_days} day(s) remain, enough time to prepare an outreach.",
                )
            )
    else:
        risks.append(
            _reason(
                "deadline_unknown",
                "Deadline unknown",
                "No deadline is stored for this lead.",
            )
        )

    # Commercial guardrails: a category match alone is not enough to be
    # "worth pursuing". Without a contact channel the lead is not actionable,
    # and without either a deadline or a volume there is no commercial signal.
    if not has_contact:
        score = min(score, 4)
    has_commercial_signal = (
        volume is not None or signals.deadline_date is not None or record_type == "private_rfp"
    )
    if not has_commercial_signal:
        score = min(score, 6)
        risks.append(
            _reason(
                "no_commercial_signal",
                "No deadline, volume or open RFP",
                "The lead is only a portal/supplier profile without a deadline, volume "
                "or concrete request, so it cannot be prioritised without more research.",
            )
        )
    if not matched and not keyword_only:
        score = min(score, 4)
    if signals.deadline_date is not None and deadline_days is not None and deadline_days < 0:
        score = min(score, 3)

    score = max(1, min(10, score))
    if signals.deadline_date is not None and deadline_days is not None and deadline_days < 0:
        verdict = PrivateFitVerdict.SKIP
    elif score >= 7:
        verdict = PrivateFitVerdict.PURSUE
    elif score >= 4:
        verdict = PrivateFitVerdict.REVIEW
    else:
        verdict = PrivateFitVerdict.SKIP

    return PrivateFitEvaluation(
        score=score,
        verdict=verdict,
        fit_reasons=tuple(reasons),
        risk_flags=tuple(risks),
        summary=_summary(score, verdict, reasons, risks),
        matched_categories=matched_categories,
        matched_codes=matched_codes,
        matched_keywords=tuple(keywords),
        deadline_days=deadline_days,
        fingerprint=_fingerprint(signals, profile),
        profile_version=profile.version,
        evaluated_at=now,
    )
