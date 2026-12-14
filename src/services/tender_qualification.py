"""Deterministic tender qualification with an optional DeepSeek assessment.

The heuristic path is the source of truth: it extracts German eligibility
requirements, evaluates them against the versioned company capability profile
and applies non-negotiable guardrails. DeepSeek may improve the narrative and
surface additional risks, but it can never remove a hard blocker or raise a
blocked tender above the heuristic score cap.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.agents.deepseek import (
    DeepSeekClient,
    DeepSeekUnavailable,
    QualificationAssessment,
    QualificationFinding,
)
from src.config import Settings
from src.models.enums import (
    AnalysisMode,
    AuditEventType,
    CompanyStage,
    DocumentAccessStatus,
    DocumentExtractionStatus,
    QualificationVerdict,
)
from src.models.orm import CompanyProfile, TenderQualification
from src.repositories.tender_qualification_repository import (
    CompanyProfileRepository,
    TenderQualificationRepository,
    qualification_dict,
)
from src.repositories.tender_repository import StoredTender, TenderRepository
from src.services.audit_service import AuditService
from src.services.cpv_registry import category_slugs_for_cpv
from src.services.tender_documents import documents_hash

__all__ = [
    "QualificationError",
    "QualificationResult",
    "TenderQualificationService",
    "apply_guardrails",
    "extract_requirements",
    "score_requirements",
]

_ISO_DATE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
_WHITESPACE = re.compile(r"[ \t]+")
_CERT_ALIASES: dict[str, tuple[str, ...]] = {
    "iso 9001": ("iso9001", "iso 9001", "din en iso 9001"),
    "iso 14001": ("iso14001", "iso 14001", "din en iso 14001"),
    "iso 50001": ("iso50001", "iso 50001", "din en iso 50001"),
    "iso 45001": ("iso45001", "iso 45001", "din en iso 45001"),
    "fsc": ("fsc", "forest stewardship council"),
    "pefc": ("pefc",),
    "eu ecolabel": ("eu ecolabel", "eu-ecolabel", "europäisches umweltzeichen"),
    "blauer engel": ("blauer engel", "blue angel"),
    "öko-tex": ("öko-tex", "oeko-tex", "oekotex"),
    "bsci": ("bsci", "amfori bsci"),
    "sedex": ("sedex",),
    "haccp": ("haccp",),
    "reach": ("reach",),
    "ce": ("ce-kennzeichnung", "ce kennzeichnung", "ce-zertifizierung"),
}
_CERT_CANONICAL = {alias: canonical for canonical, aliases in _CERT_ALIASES.items() for alias in aliases}
_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "toilet_paper": ("toilettenpapier", "toilet paper", "klopapier", "wc-papier", "wc papier"),
    "paper_towels": (
        "handtuchpapier",
        "papierhandtuch",
        "papierhandtücher",
        "rollenhandtuch",
        "faltpapier",
        "handtücher",
        "paper towel",
    ),
    "hygiene_paper": (
        "hygienepapier",
        "tissue",
        "krepppapier",
        "hygiene paper",
        "hygieneartikel",
        "hygienematerial",
        "hygiene",
    ),
    "napkins": ("serviette", "servietten", "tischserviette", "napkin"),
    "waste_bags": (
        "müllsack",
        "müllsäcke",
        "abfallsack",
        "abfallbeutel",
        "müllbeutel",
        "garbage bag",
        "waste bag",
        "restmüll",
    ),
    "gloves": ("handschuh", "handschuhe", "nitril", "latex", "vinyl", "glove"),
    "cleaning_chemicals": (
        "reinigungsmittel",
        "desinfektionsmittel",
        "desinfektion",
        "seife",
        "spülmittel",
        "cleaning chemical",
    ),
    "bin_liners": ("abfallbehälter", "bin liner", "mülltonne"),
}
_REGION_WORDS: dict[str, tuple[str, ...]] = {
    "DE": ("deutschland", "bundesweit", "bundesrepublik"),
    "BW": ("baden-württemberg", "baden württemberg"),
    "BY": ("bayern", "bayerisch"),
    "BE": ("berlin",),
    "BB": ("brandenburg",),
    "HB": ("bremen",),
    "HH": ("hamburg",),
    "HE": ("hessen",),
    "MV": ("mecklenburg-vorpommern", "mecklenburg vorpommern"),
    "NI": ("niedersachsen",),
    "NW": ("nordrhein-westfalen", "nordrhein westfalen", "nrw"),
    "RP": ("rheinland-pfalz", "rheinland pfalz"),
    "SL": ("saarland",),
    "SN": ("sachsen",),
    "ST": ("sachsen-anhalt", "sachsen anhalt"),
    "SH": ("schleswig-holstein", "schleswig holstein"),
    "TH": ("thüringen", "thueringen"),
    "AT": ("österreich", "oesterreich", "austria"),
    "CH": ("schweiz", "switzerland"),
    "EU": ("europaweit", "europäische union", "eu-weit", "european union"),
}
_ELIGIBILITY_WORDS = (
    "eignung",
    "eignungskriter",
    "ausschluss",
    "bewerbungsbeding",
    "teilnahmebeding",
    "vergabebeding",
    "referenz",
    "umsatz",
    "zertifiz",
    "nachweis",
    "erforderlich",
    "zwingend",
)
_CATEGORY_TEXT_LIMIT = 200_000


class QualificationError(RuntimeError):
    """Raised when a tender cannot be qualified."""


@dataclass(slots=True)
class QualificationResult:
    qualification: TenderQualification
    created: bool
    cached: bool = False
    stale: bool = False


@dataclass(slots=True)
class HeuristicAssessment:
    fit_score: int
    verdict: QualificationVerdict
    hard_blockers: list[dict[str, Any]] = field(default_factory=list)
    soft_risks: list[dict[str, Any]] = field(default_factory=list)
    strengths: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""


def _normalize(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = _WHITESPACE.sub(" ", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def _sentence(text: str, start: int, end: int, *, radius: int = 260) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    snippet = text[left:right]
    snippet = snippet.replace("\n", " ")
    return re.sub(r"\s+", " ", snippet).strip()[:1000]


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n{2,}", text)
    return [part.strip() for part in parts if part.strip()]


def _eligibility_text(text: str) -> str:
    lowered = text.casefold()
    if not any(word in lowered for word in _ELIGIBILITY_WORDS):
        return ""
    lines = text.splitlines()
    selected: list[str] = []
    for index, line in enumerate(lines):
        if any(word in line.casefold() for word in _ELIGIBILITY_WORDS):
            selected.extend(lines[max(0, index - 1) : min(len(lines), index + 2)])
    return "\n".join(dict.fromkeys(selected))


def _parse_number(raw: str, unit: str | None = None) -> float | None:
    value = raw.strip().replace(" ", "")
    if not value:
        return None
    unit = (unit or "").casefold()
    multiplier = 1.0
    if unit.startswith("mio") or unit.startswith("million"):
        multiplier = 1_000_000.0
    elif unit.startswith("tsd") or unit.startswith("tausend"):
        multiplier = 1_000.0
    if "," in value:
        value = value.replace(".", "").replace(",", ".")
    elif value.count(".") > 1:
        value = value.replace(".", "")
    elif value.count(".") == 1:
        whole, fraction = value.split(".", 1)
        if len(fraction) == 3 and whole.isdigit():
            value = whole + fraction
    try:
        parsed = float(value)
    except ValueError:
        return None
    return parsed * multiplier


def _money(raw: str, unit: str | None = None) -> float | None:
    value = _parse_number(raw, unit)
    if value is None:
        return None
    return round(value, 2)


def _number_word(raw: str) -> int | None:
    words = {
        "ein": 1,
        "eine": 1,
        "einer": 1,
        "zwei": 2,
        "drei": 3,
        "vier": 4,
        "fünf": 5,
        "fuenf": 5,
        "sechs": 6,
        "sieben": 7,
        "acht": 8,
        "neun": 9,
        "zehn": 10,
    }
    return words.get(raw.casefold())


def _explicitly_negated(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 80) : min(len(text), end + 80)].casefold()
    return any(
        phrase in window
        for phrase in (
            "nicht erforderlich",
            "nicht notwendig",
            "keine referenz",
            "keine referenzen",
            "nicht gefordert",
            "entfällt",
            "entfaellt",
        )
    )


def _find_reference_requirement(text: str) -> tuple[bool, int, str, str | None]:
    lowered = text.casefold()
    number_pattern = re.compile(
        r"(?:mindestens|min\.?|wenigstens|zumindest|bitte)?\s*"
        r"(\d{1,2}|ein(?:e|er)?|zwei|drei|vier|fünf|fuenf|sechs|sieben|acht|neun|zehn)\s+"
        r"(?:vergleichbare[n]?\s+)?(?:öffentliche[n]?\s+)?"
        r"(?:referenz(?:en)?|aufträg(?:e)?|projekte?)\b",
        re.IGNORECASE,
    )
    for match in number_pattern.finditer(text):
        if _explicitly_negated(text, match.start(), match.end()):
            continue
        value = _number_word(match.group(1)) or int(match.group(1))
        if value <= 0:
            continue
        scope = "public" if "öffentlich" in match.group(0).casefold() else "any"
        return True, value, scope, _sentence(text, match.start(), match.end())
    if re.search(
        r"(?:referenz(?:en)?|referenzerfahrung|referenznachweis)"
        r"[^.\n]{0,80}(?:erforderlich|zwingend|nachzuweisen|vorzulegen|beizufügen)",
        lowered,
    ) or re.search(
        r"(?:erforderlich|zwingend|nachzuweisen|vorzulegen|beizufügen)"
        r"[^.\n]{0,80}(?:referenz(?:en)?|referenzerfahrung)",
        lowered,
    ):
        public = "öffentlich" in lowered
        return True, 0, "public" if public else "any", None
    return False, 0, "any", None


def _find_turnover(text: str) -> tuple[float | None, str | None]:
    pattern = re.compile(
        r"(?:jahresumsatz|mindestumsatz|umsatz|gesamtumsatz)\b"
        r"[^.\n]{0,100}?(\d[\d.,]*)\s*(mio\.?|millionen?|tsd\.?|tausend)?\s*(?:eur|€)?",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        eligibility = _sentence(text, match.start(), match.end(), radius=180).casefold()
        if not any(
            word in eligibility for word in ("eignung", "mindest", "erforder", "nachweis", "ausschluss")
        ):
            continue
        amount = _money(match.group(1), match.group(2))
        if amount and amount >= 10_000:
            return amount, _sentence(text, match.start(), match.end())
    return None, None


def _find_contract_value(text: str) -> tuple[float | None, str | None]:
    pattern = re.compile(
        r"(?:auftragswert|geschätzter wert|geschätzter auftragswert|budget|"
        r"volumen|wert des auftrags|investitionsvolumen)"
        r"[^.\n]{0,80}?(\d[\d.,]*)\s*(mio\.?|millionen?|tsd\.?|tausend)?\s*(?:eur|€)?",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        amount = _money(match.group(1), match.group(2))
        if amount and amount >= 1_000:
            return amount, _sentence(text, match.start(), match.end())
    return None, None


def _find_years(text: str) -> tuple[int | None, str | None]:
    pattern = re.compile(
        r"(?:mindestens|min\.?|wenigstens|seit)\s+(\d{1,2})\s*(?:jahre?n?)\b"
        r"[^.\n]{0,80}(?:tätig|erfahrung|unternehmen|firma|bestehen|am markt)?",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        context = _sentence(text, match.start(), match.end(), radius=160).casefold()
        if not any(
            word in context
            for word in ("unternehmen", "firma", "tätig", "erfahrung", "bestehen", "eignung", "auftrag")
        ):
            continue
        return int(match.group(1)), _sentence(text, match.start(), match.end())
    return None, None


def _find_certifications(text: str) -> list[dict[str, str]]:
    found: dict[str, str] = {}
    for sentence in _sentences(text):
        lowered = sentence.casefold()
        requirement = any(
            word in lowered
            for word in (
                "zertifiz",
                "nachweis",
                "nachzuweisen",
                "vorzulegen",
                "erforderlich",
                "zwingend",
                "muss",
                "eignung",
                "ausschluss",
            )
        )
        if not requirement:
            continue
        for alias, canonical in _CERT_CANONICAL.items():
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", lowered):
                found.setdefault(canonical, sentence[:1000])
    return [{"name": name, "evidence": evidence} for name, evidence in found.items()]


def _find_region(text: str) -> tuple[str | None, str | None, bool]:
    lowered = text.casefold()
    seat_required = bool(
        re.search(
            r"(?:sitz|niederlassung|betriebsstätte|betriebsstaette|ansässig|ansaessig)"
            r"[^.\n]{0,100}(?:in|im)\s+",
            lowered,
        )
    )
    for code, words in _REGION_WORDS.items():
        for word in words:
            index = lowered.find(word)
            if index < 0:
                continue
            context = lowered[max(0, index - 140) : index + 140]
            if any(
                marker in context
                for marker in (
                    "sitz",
                    "niederlassung",
                    "ansässig",
                    "ansaessig",
                    "lieferung",
                    "leistungsort",
                    "ausführungsort",
                    "ausfuehrungsort",
                    "gebiet",
                    "region",
                )
            ):
                return code, _sentence(text, index, index + len(word)), seat_required
    return None, None, seat_required


def _find_categories(text: str) -> list[str]:
    lowered = text.casefold()
    return [
        category
        for category, keywords in _CATEGORY_KEYWORDS.items()
        if any(keyword in lowered for keyword in keywords)
    ]


def _find_consortium(text: str) -> tuple[bool | None, str | None]:
    lowered = text.casefold()
    for marker in ("arbeitsgemeinschaft", "bieterkonsortium", "konsortium", "nachunternehmer"):
        index = lowered.find(marker)
        if index < 0:
            continue
        context = lowered[max(0, index - 120) : index + 160]
        if any(
            phrase in context
            for phrase in (
                "nicht zulässig",
                "nicht zulaessig",
                "nicht gestattet",
                "ausgeschlossen",
                "unzulässig",
                "unzulaessig",
                "nicht erlaubt",
            )
        ):
            return False, _sentence(text, index, index + len(marker))
        return True, _sentence(text, index, index + len(marker))
    return None, None


def _deadline_days(stored: StoredTender) -> int | None:
    deadline = stored.tender.submission_deadline
    if deadline is None:
        return None
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    delta = deadline - datetime.now(UTC)
    return max(0, delta.days)


def extract_requirements(
    stored: StoredTender,
    profile: CompanyProfile,
    *,
    text: str | None = None,
) -> dict[str, Any]:
    """Extract German eligibility requirements from tender evidence."""

    source = _normalize(text if text is not None else _tender_text(stored))
    scoped = _eligibility_text(source) or source
    reference_required, reference_count, reference_scope, reference_evidence = _find_reference_requirement(
        scoped
    )
    turnover, turnover_evidence = _find_turnover(scoped)
    contract_value, contract_evidence = _find_contract_value(source)
    years, years_evidence = _find_years(scoped)
    certifications = _find_certifications(scoped)
    region, region_evidence, seat_required = _find_region(scoped)
    consortium_allowed, consortium_evidence = _find_consortium(scoped)
    tender_categories = _find_categories(source)
    for cpv_code in stored.tender.cpv_codes:
        for slug in category_slugs_for_cpv(cpv_code):
            if slug not in tender_categories:
                tender_categories.append(slug)
    profile_categories = {category.casefold() for category in profile.core_product_categories}
    matched_categories = [category for category in tender_categories if category in profile_categories]
    evidence = [
        {"label": label, "quote": quote}
        for label, quote in (
            ("reference requirement", reference_evidence),
            ("turnover requirement", turnover_evidence),
            ("contract value", contract_evidence),
            ("years in operation", years_evidence),
            ("required region", region_evidence),
            ("consortium clause", consortium_evidence),
        )
        if quote
    ]
    evidence.extend(
        {"label": f"required certification: {cert['name']}", "quote": cert["evidence"]}
        for cert in certifications
    )
    return {
        "reference_required": reference_required,
        "min_reference_count": reference_count,
        "reference_scope": reference_scope,
        "min_turnover_eur": turnover,
        "min_years_in_operation": years,
        "required_certifications": [cert["name"] for cert in certifications],
        "required_region": region,
        "required_region_is_seat": seat_required,
        "contract_value_eur": contract_value,
        "consortium_allowed": consortium_allowed,
        "tender_categories": tender_categories,
        "matched_categories": matched_categories,
        "deadline_days": _deadline_days(stored),
        "document_count": len(stored.documents),
        "evidence": evidence,
        "eligibility_text_found": any(
            word in source.casefold() for word in ("eignung", "ausschluss", "bewerbungsbeding")
        ),
    }


def _llm_context(text: str, limit: int) -> str:
    """Prioritize German eligibility sections when the evidence exceeds the cap."""

    if len(text) <= limit:
        return text
    scoped = _eligibility_text(text)
    if scoped:
        return (f"[Eligibility excerpts]\n{scoped}\n\n[Full notice excerpt]\n{text}")[:limit]
    return text[:limit]


def _tender_text(stored: StoredTender) -> str:
    tender = stored.tender
    lines = [
        f"Tender: {tender.title}",
        f"Client: {tender.client_name}",
        f"Procedure: {tender.procedure.value}",
        f"Tender number: {tender.tender_number}",
        f"CPV: {', '.join(tender.cpv_codes)}",
    ]
    if tender.description:
        lines.append(f"Description: {tender.description}")
    for item in tender.items:
        lines.append(
            f"Position {item.position_number} | {item.short_text} | "
            f"{item.long_text or ''} | {item.quantity} {item.unit.value}"
        )
    for document in stored.documents:
        if document.extracted_text:
            lines.append(f"\n[Document: {document.filename}]\n{document.extracted_text}")
    return "\n".join(lines)[:_CATEGORY_TEXT_LIMIT]


def _profile_certifications(profile: CompanyProfile) -> set[str]:
    result: set[str] = set()
    for raw in profile.certifications or []:
        normalized = re.sub(r"[^a-z0-9äöüß]+", " ", raw.casefold()).strip()
        result.add(normalized)
        for alias, canonical in _CERT_CANONICAL.items():
            if alias in raw.casefold():
                result.add(canonical)
    return result


def _requirement_satisfied(
    required: str,
    profile_certs: set[str],
) -> bool:
    normalized = required.casefold()
    if normalized in profile_certs:
        return True
    aliases = _CERT_ALIASES.get(required, ())
    return any(alias in profile_certs for alias in aliases)


def _money_decimal(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _add(
    target: list[dict[str, Any]],
    *,
    code: str,
    label: str,
    detail: str,
    evidence: str | None = None,
    severity: str = "soft",
) -> None:
    if any(existing["code"] == code for existing in target):
        return
    target.append(
        {
            "code": code,
            "label": label,
            "detail": detail,
            "evidence": evidence,
            "severity": "hard" if code.startswith("hard_") else severity,
        }
    )


def score_requirements(
    *,
    requirements: dict[str, Any],
    profile: CompanyProfile,
    matched_supplier_count: int,
    has_documents: bool,
    gated: bool,
) -> HeuristicAssessment:
    """Apply deterministic eligibility rules and a reproducible 1-10 score."""

    hard: list[dict[str, Any]] = []
    soft: list[dict[str, Any]] = []
    strengths: list[dict[str, Any]] = []
    profile_certs = _profile_certifications(profile)
    reference_required = bool(requirements["reference_required"])
    reference_count = int(requirements["min_reference_count"] or 0)
    reference_scope = str(requirements["reference_scope"] or "any")

    if reference_required:
        insufficient = reference_count > profile.reference_count
        if reference_scope == "public" and not profile.has_public_sector_references:
            insufficient = True
        if not profile.has_public_sector_references and profile.reference_count == 0:
            insufficient = True
        if insufficient:
            needed = reference_count or 1
            _add(
                hard,
                code="hard_references_not_met",
                label="Mandatory reference requirement not met",
                detail=(
                    f"The tender requires {needed} "
                    f"{'public-sector ' if reference_scope == 'public' else ''}reference(s); "
                    f"the company profile records {profile.reference_count} and "
                    f"public-sector references={'yes' if profile.has_public_sector_references else 'no'}."
                ),
                evidence=_first_evidence(requirements, "reference requirement"),
            )
        else:
            _add(
                strengths,
                code="references_met",
                label="Reference requirement met",
                detail=(
                    f"The profile records {profile.reference_count} reference(s), covering the "
                    f"required {reference_count or 'unspecified number'}."
                ),
            )
    elif profile.has_public_sector_references:
        _add(
            strengths,
            code="public_references_available",
            label="Public-sector references available",
            detail=f"The profile records {profile.reference_count} public-sector reference(s).",
        )
    elif profile.company_stage is CompanyStage.STARTUP:
        _add(
            soft,
            code="no_public_references",
            label="No public-sector references yet",
            detail="The startup profile cannot yet show public-sector reference projects.",
        )

    turnover = requirements.get("min_turnover_eur")
    annual_revenue = _money_decimal(profile.annual_revenue_eur)
    if turnover:
        if annual_revenue is None:
            _add(
                soft,
                code="turnover_unverified",
                label="Turnover requirement cannot be verified",
                detail=f"The tender asks for at least EUR {turnover:,.0f}; no annual revenue is stored.",
                evidence=_first_evidence(requirements, "turnover requirement"),
            )
        elif annual_revenue < float(turnover):
            _add(
                hard,
                code="hard_turnover_below_requirement",
                label="Annual turnover below the mandatory threshold",
                detail=(
                    f"Required minimum turnover EUR {float(turnover):,.0f}; profile annual revenue "
                    f"EUR {annual_revenue:,.0f}."
                ),
                evidence=_first_evidence(requirements, "turnover requirement"),
            )
        else:
            _add(
                strengths,
                code="turnover_met",
                label="Turnover requirement met",
                detail=f"Profile annual revenue covers the required EUR {float(turnover):,.0f}.",
            )

    minimum_years = requirements.get("min_years_in_operation")
    if minimum_years and int(minimum_years) > profile.years_in_operation:
        _add(
            hard,
            code="hard_years_in_operation_not_met",
            label="Minimum years in operation not met",
            detail=(
                f"The tender requires at least {minimum_years} year(s); the profile records "
                f"{profile.years_in_operation}."
            ),
            evidence=_first_evidence(requirements, "years in operation"),
        )
    elif minimum_years:
        _add(
            strengths,
            code="years_in_operation_met",
            label="Years-in-operation requirement met",
            detail=f"The profile covers the required {minimum_years} year(s).",
        )

    for required_cert in requirements.get("required_certifications") or []:
        if not _requirement_satisfied(str(required_cert), profile_certs):
            _add(
                hard,
                code=f"hard_missing_certification_{re.sub(r'[^a-z0-9]+', '_', str(required_cert).casefold())}",
                label=f"Required certification missing: {required_cert}",
                detail=f"The tender requires {required_cert}, which is not recorded in the company profile.",
                evidence=_first_evidence(requirements, f"required certification: {required_cert}"),
            )
    if requirements.get("required_certifications") and all(
        _requirement_satisfied(str(cert), profile_certs) for cert in requirements["required_certifications"]
    ):
        _add(
            strengths,
            code="certifications_met",
            label="All required certifications are available",
            detail=", ".join(requirements["required_certifications"]),
        )

    contract_value = requirements.get("contract_value_eur")
    max_contract = _money_decimal(profile.max_contract_value_eur)
    if contract_value:
        if max_contract is not None and float(contract_value) > max_contract:
            _add(
                hard,
                code="hard_contract_value_above_capacity",
                label="Contract value exceeds the company capacity cap",
                detail=(
                    f"Estimated contract value EUR {float(contract_value):,.0f} exceeds the profile "
                    f"cap of EUR {max_contract:,.0f}."
                ),
                evidence=_first_evidence(requirements, "contract value"),
            )
        elif max_contract is not None:
            _add(
                strengths,
                code="contract_value_within_capacity",
                label="Contract value within capacity",
                detail=f"Estimated EUR {float(contract_value):,.0f} is below the capacity cap.",
            )

    region = requirements.get("required_region")
    regions = {str(value).upper() for value in profile.target_regions}
    region_is_seat = bool(requirements.get("required_region_is_seat"))
    if region:
        if region not in regions and region_is_seat:
            _add(
                hard,
                code="hard_region_outside_target",
                label="Registered seat outside the target region",
                detail=f"The tender requires a seat/office in {region}; profile targets {sorted(regions)}.",
                evidence=_first_evidence(requirements, "required region"),
            )
        elif region not in regions:
            _add(
                soft,
                code="region_outside_target",
                label="Delivery region outside the usual target market",
                detail=f"The tender points to {region}; profile targets {sorted(regions)}.",
                evidence=_first_evidence(requirements, "required region"),
            )
        else:
            _add(
                strengths,
                code="region_match",
                label="Target region match",
                detail=f"The tender region {region} is covered by the profile.",
            )

    consortium_allowed = requirements.get("consortium_allowed")
    if consortium_allowed is False and not profile.can_use_subcontractors_or_consortium:
        _add(
            hard,
            code="hard_subcontracting_forbidden",
            label="Consortium/subcontracting is required but not available",
            detail="The tender forbids subcontracting/consortium and the profile does not allow it.",
            evidence=_first_evidence(requirements, "consortium clause"),
        )
    elif consortium_allowed is True and profile.can_use_subcontractors_or_consortium:
        _add(
            strengths,
            code="consortium_available",
            label="Consortium or subcontracting available",
            detail="The profile permits consortium/subcontractor delivery.",
        )

    categories = requirements.get("tender_categories") or []
    matched_categories = requirements.get("matched_categories") or []
    if matched_categories:
        _add(
            strengths,
            code="category_match",
            label="Core product category match",
            detail=", ".join(matched_categories),
        )
    elif categories:
        _add(
            soft,
            code="category_mismatch",
            label="No overlap with core product categories",
            detail=f"Tender categories {categories} are outside the profile portfolio.",
        )
    else:
        _add(
            soft,
            code="category_mismatch",
            label="No portfolio category identified",
            detail="The notice text does not identify a hygiene-paper or cleaning-supply category.",
        )
    if matched_supplier_count > 0:
        _add(
            strengths,
            code="supplier_coverage",
            label="Active supplier coverage",
            detail=f"{matched_supplier_count} active supplier(s) cover the matched categories.",
        )

    deadline_days = requirements.get("deadline_days")
    if deadline_days is not None:
        if deadline_days <= 7:
            _add(
                soft,
                code="deadline_critical",
                label="Very short submission deadline",
                detail=f"Only {deadline_days} day(s) remain until the submission deadline.",
            )
        elif deadline_days <= 14:
            _add(
                soft,
                code="deadline_tight",
                label="Tight submission deadline",
                detail=f"{deadline_days} day(s) remain until the submission deadline.",
            )

    if not has_documents and not gated:
        _add(
            soft,
            code="documents_not_extracted",
            label="No structured tender documents available",
            detail="The assessment relies on the notice text and parsed positions only.",
        )

    score = 5
    if matched_categories:
        score += 2
    else:
        score -= 2
    if matched_supplier_count > 0:
        score += 1
    if reference_required and not any(blocker["code"] == "hard_references_not_met" for blocker in hard):
        score += 2
    elif not reference_required and profile.has_public_sector_references:
        score += 1
    if requirements.get("required_certifications") and not any(
        blocker["code"].startswith("hard_missing_certification") for blocker in hard
    ):
        score += 1
    if region and region in regions:
        score += 1
    if profile.company_stage is CompanyStage.STARTUP:
        score -= 1
    elif profile.company_stage is CompanyStage.ESTABLISHED:
        score += 1
    if deadline_days is not None and deadline_days <= 7:
        score -= 2
    elif deadline_days is not None and deadline_days <= 14:
        score -= 1
    if not has_documents and not gated:
        score -= 1
    if any(risk["code"] == "no_public_references" for risk in soft):
        score -= 1
    if gated:
        score = min(score, 4)

    score = max(1, min(10, score))
    if hard:
        score = min(score, 4)
        verdict = QualificationVerdict.SKIP
    elif gated:
        verdict = QualificationVerdict.NEEDS_DOCUMENTS
    elif score >= 8:
        verdict = QualificationVerdict.RECOMMENDED
    elif score >= 5:
        verdict = QualificationVerdict.CONSIDER
    else:
        verdict = QualificationVerdict.SKIP

    summary = _summary(score, verdict, hard, soft, matched_categories, matched_supplier_count)
    return HeuristicAssessment(
        fit_score=score,
        verdict=verdict,
        hard_blockers=hard,
        soft_risks=soft,
        strengths=strengths,
        summary=summary,
    )


def _first_evidence(requirements: dict[str, Any], label: str) -> str | None:
    for item in requirements.get("evidence") or []:
        if item.get("label") == label and item.get("quote"):
            return str(item["quote"])
    return None


def _summary(
    score: int,
    verdict: QualificationVerdict,
    hard: list[dict[str, Any]],
    soft: list[dict[str, Any]],
    categories: list[str],
    supplier_count: int,
) -> str:
    if hard:
        return (
            f"Bid score {score}/10 ({verdict.value}): {len(hard)} hard blocker(s) prevent a "
            f"compliant bid. Core category matches: {', '.join(categories) or 'none'}; "
            f"active supplier coverage: {supplier_count}."
        )
    if verdict is QualificationVerdict.NEEDS_DOCUMENTS:
        return (
            f"Bid score {score}/10 (NEEDS_DOCUMENTS): eligibility documents are gated or missing, "
            f"so the mandatory criteria cannot be verified yet. Core category matches: "
            f"{', '.join(categories) or 'none'}."
        )
    return (
        f"Bid score {score}/10 ({verdict.value}): {len(soft)} soft risk(s), core category "
        f"matches: {', '.join(categories) or 'none'}, active supplier coverage: "
        f"{supplier_count}."
    )


def _assessment_to_dict(assessment: QualificationAssessment) -> dict[str, Any]:
    return assessment.model_dump()


def _findings(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, QualificationFinding):
            output.append(item.model_dump())
        elif isinstance(item, dict):
            try:
                output.append(QualificationFinding.model_validate(item).model_dump())
            except Exception:
                continue
    return output


def _merge_findings(
    heuristic: list[dict[str, Any]],
    llm: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged = list(heuristic)
    codes = {item.get("code") for item in merged}
    for item in llm:
        if item.get("code") not in codes:
            merged.append(item)
            codes.add(item.get("code"))
    return merged


def _stale(
    existing: TenderQualification | None,
    *,
    profile_version: int,
    document_hash: str,
) -> bool:
    return (
        existing is None
        or existing.profile_version != profile_version
        or existing.documents_hash != document_hash
    )


def apply_guardrails(
    *,
    heuristic_score: int,
    hard_blockers: list[dict[str, Any]],
    gated: bool,
    matched_categories: list[str],
    llm_score: int | None = None,
) -> tuple[int, QualificationVerdict]:
    """Apply non-negotiable score/verdict rules to heuristic and LLM output.

    A hard blocker always caps the score at 4 and forces ``SKIP``. Gated
    documents force ``NEEDS_DOCUMENTS``. An LLM cannot raise a tender above the
    heuristic cap when no core category matched.
    """

    score = heuristic_score
    if llm_score is not None:
        # The model may lower confidence for risks it found, but it can never
        # raise the deterministic baseline.
        score = min(heuristic_score, max(1, min(10, int(llm_score))))
    if hard_blockers:
        score = min(score, 4, heuristic_score)
        return score, QualificationVerdict.SKIP
    if gated:
        return min(score, 4), QualificationVerdict.NEEDS_DOCUMENTS
    if not matched_categories:
        score = min(score, 4)
    score = max(1, min(10, score))
    if score >= 8:
        return score, QualificationVerdict.RECOMMENDED
    if score >= 5:
        return score, QualificationVerdict.CONSIDER
    return score, QualificationVerdict.SKIP


def _document_context(stored: StoredTender) -> tuple[str, bool]:
    """Return the evidence text and whether eligibility docs are gated/missing."""

    status = (stored.document_access_status or "").casefold()
    docs = list(stored.documents)
    extracted = [
        doc
        for doc in docs
        if doc.extraction_status is DocumentExtractionStatus.EXTRACTED and doc.extracted_text
    ]
    gated = status == DocumentAccessStatus.PORTAL_LOGIN_REQUIRED.value
    if docs and not extracted and not stored.tender.description and not stored.tender.items:
        # Documents exist but every one was unreadable (for example a scanned
        # PDF) and there is no notice text to fall back on.
        gated = True
    return _tender_text(stored), gated


class TenderQualificationService:
    """Evaluate tenders against the single-tenant company profile."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        llm: Any | None = None,
        audit: AuditService | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.profile_repository = CompanyProfileRepository(session)
        self.repository = TenderQualificationRepository(session)
        self.tender_repository = TenderRepository(session)
        self.audit = audit or AuditService(session)
        self._llm = llm

    def _client(self) -> Any | None:
        if self._llm is not None:
            return self._llm
        if not self.settings.deepseek_api_key:
            return None
        try:
            self._llm = DeepSeekClient.from_settings(self.settings)
        except DeepSeekUnavailable:
            return None
        return self._llm

    async def evaluate(
        self,
        tender_id: UUID,
        *,
        actor: str,
        force: bool = False,
        use_llm: bool | None = None,
    ) -> QualificationResult:
        stored = await self.tender_repository.get(tender_id)
        if stored is None:
            raise QualificationError(f"tender {tender_id} does not exist")
        profile = await self.profile_repository.get()
        docs = await self.repository.documents(tender_id)
        doc_hash = documents_hash(docs)
        existing = await self.repository.get(tender_id)
        if (
            existing is not None
            and not force
            and not _stale(existing, profile_version=profile.version, document_hash=doc_hash)
        ):
            return QualificationResult(qualification=existing, created=False, cached=True, stale=False)

        text, gated = _document_context(stored)
        requirements = extract_requirements(stored, profile, text=text)
        matched_supplier_count = await self.profile_repository.supplier_match_count(
            requirements["matched_categories"]
        )
        heuristic = score_requirements(
            requirements=requirements,
            profile=profile,
            matched_supplier_count=matched_supplier_count,
            has_documents=bool(docs),
            gated=gated,
        )

        assessment: dict[str, Any] | None = None
        analysis_mode = AnalysisMode.HEURISTIC_FALLBACK
        should_use_llm = self.settings.qualification_auto_enabled if use_llm is None else use_llm
        client = self._client() if should_use_llm else None
        if client is not None:
            try:
                raw = client.assess_tender_qualification(
                    tender_context=_llm_context(text, self.settings.qualification_context_chars),
                    profile_json=json.dumps(_profile_payload(profile), ensure_ascii=False),
                    extracted_requirements_json=json.dumps(requirements, ensure_ascii=False, default=str),
                )
                if isinstance(raw, dict):
                    assessment = QualificationAssessment.model_validate(raw).model_dump()
                else:
                    assessment = _assessment_to_dict(raw)
                analysis_mode = AnalysisMode.DEEPSEEK_LLM
            except Exception:
                assessment = None

        hard = list(heuristic.hard_blockers)
        soft = list(heuristic.soft_risks)
        strengths = list(heuristic.strengths)
        summary = heuristic.summary
        llm_score: int | None = None
        if assessment is not None:
            hard = _merge_findings(hard, _findings(assessment.get("hard_blockers")))
            soft = _merge_findings(soft, _findings(assessment.get("soft_risks")))
            strengths = _merge_findings(strengths, _findings(assessment.get("strengths")))
            llm_score = int(assessment.get("fit_score", heuristic.fit_score))
            if assessment.get("summary"):
                summary = str(assessment["summary"])[:2000]
                if hard and heuristic.hard_blockers:
                    summary = (
                        f"{summary} Deterministic guardrail: {len(hard)} hard blocker(s) force SKIP "
                        f"and cap the score at 4."
                    )[:2000]

        fit_score, verdict = apply_guardrails(
            heuristic_score=heuristic.fit_score,
            hard_blockers=hard,
            gated=gated,
            matched_categories=list(requirements["matched_categories"]),
            llm_score=llm_score,
        )

        row = await self.repository.upsert(
            tender_id,
            profile_version=profile.version,
            documents_hash=doc_hash,
            fit_score=fit_score,
            verdict=verdict,
            hard_blockers=hard,
            soft_risks=soft,
            strengths=strengths,
            extracted_requirements=requirements,
            matched_supplier_count=matched_supplier_count,
            summary=summary,
            analysis_mode=analysis_mode,
        )
        await self.audit.append(
            event_type=AuditEventType.TENDER_QUALIFICATION_EVALUATED,
            actor=actor,
            entity_type="tender",
            entity_id=str(tender_id),
            payload={
                "tender_number": stored.tender.tender_number,
                "profile_version": profile.version,
                "fit_score": fit_score,
                "verdict": verdict.value,
                "hard_blockers": len(hard),
                "soft_risks": len(soft),
                "analysis_mode": analysis_mode.value,
                "documents_hash": doc_hash,
            },
        )
        return QualificationResult(qualification=row, created=existing is None, stale=False)

    async def evaluate_batch(
        self,
        *,
        actor: str,
        owner: str | None = None,
        tender_ids: list[UUID] | None = None,
        force: bool = False,
        use_llm: bool | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        maximum = limit or self.settings.qualification_batch_limit
        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        created = 0
        updated = 0
        skipped = 0
        if tender_ids:
            candidates = [(await self.tender_repository.get(item), item) for item in tender_ids[:maximum]]
        else:
            candidates = [
                (stored, stored.tender.id)
                for stored in await self.tender_repository.list_tenders(owner=owner, limit=maximum)
            ]
        for stored, tender_id in candidates:
            if stored is None:
                errors.append({"tender_id": str(tender_id), "error": "tender not found"})
                continue
            if owner is not None and stored.tender.owner is not None and stored.tender.owner != owner:
                errors.append({"tender_id": str(tender_id), "error": "tender is not accessible"})
                continue
            try:
                result = await self.evaluate(
                    tender_id,
                    actor=actor,
                    force=force,
                    use_llm=use_llm,
                )
            except Exception as exc:
                errors.append({"tender_id": str(tender_id), "error": str(exc)})
                continue
            if result.created:
                created += 1
            elif result.cached:
                skipped += 1
            else:
                updated += 1
            results.append(
                {
                    "tender_id": str(tender_id),
                    "created": result.created,
                    "cached": result.cached,
                    "qualification": qualification_dict(result.qualification),
                }
            )
        return {
            "evaluated": len(results),
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "errors": errors,
            "results": results,
        }


def _profile_payload(profile: CompanyProfile) -> dict[str, Any]:
    return {
        "version": profile.version,
        "company_stage": profile.company_stage.value,
        "years_in_operation": profile.years_in_operation,
        "annual_revenue_eur": _money_decimal(profile.annual_revenue_eur),
        "max_contract_value_eur": _money_decimal(profile.max_contract_value_eur),
        "has_public_sector_references": profile.has_public_sector_references,
        "reference_count": profile.reference_count,
        "max_single_reference_eur": _money_decimal(profile.max_single_reference_eur),
        "certifications": list(profile.certifications or []),
        "target_regions": list(profile.target_regions or []),
        "core_product_categories": list(profile.core_product_categories or []),
        "can_use_subcontractors_or_consortium": profile.can_use_subcontractors_or_consortium,
        "capability_notes": profile.capability_notes,
    }
