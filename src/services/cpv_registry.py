"""Central CPV product taxonomy and selection helpers.

Every scraper, ingestion filter and tender-board filter reads its CPV families
from this module.  Keeping the catalogue in one place means a code added to a
category immediately becomes available to portal queries, ingestion validation,
the ``GET /tenders/cpv-categories`` API and the dashboard filter.

Codes are stored in the official ``########-C`` form.  Comparisons always use
the eight-digit base so a notice published as ``19640000-2`` still matches a
registry entry written as ``19640000-4``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "CPV_CATEGORIES",
    "CPV_CATEGORY_BY_SLUG",
    "CpvCategory",
    "CpvCode",
    "CpvSelection",
    "all_cpv_bases",
    "all_cpv_codes",
    "category_for_cpv",
    "category_slugs_for_cpv",
    "cpv_base",
    "cpv_categories_payload",
    "cpv_search_pattern",
    "default_cpv_selection",
    "empty_cpv_selection",
    "filter_cpv",
    "is_known_cpv",
    "normalize_cpv",
    "resolve_cpv_selection",
    "selection_from_metadata",
    "selection_to_metadata",
    "split_cpv_values",
]

_CPV_RE = re.compile(r"(?<!\d)(\d{8})(?:-(\d))?(?!\d)")
_CPV_TOKEN_RE = re.compile(r"^(\d{4,8})(?:-(\d))?$")
_CPV_ANY_RE = re.compile(r"(?<!\d)(\d{4,8})(?:-(\d))?(?!\d)")


def cpv_search_pattern(value: str, *, broaden_exact: bool = False) -> str | None:
    """Return a CPV pattern accepted by TED-style expert search.

    TED accepts eight-digit codes and wildcard prefixes, but rejects bare
    four/six-digit prefixes.  Exact child codes may also be absent from its
    vocabulary, so callers can request a six-digit wildcard fallback.
    """

    raw = value.strip()
    wildcard = raw.endswith("*")
    digits = re.sub(r"[^0-9]", "", raw)
    if not digits:
        return None
    base = digits[:8]
    if wildcard:
        return f"{base}*"
    if len(base) < 8:
        return f"{base}*"
    if broaden_exact and len(base) == 8:
        return f"{base[:6]}*"
    return base


def normalize_cpv(value: str) -> str | None:
    """Return the canonical ``########-C`` form when present in ``value``."""

    match = _CPV_RE.search(value or "")
    if match is None:
        return None
    base, check = match.groups()
    return f"{base}-{check}" if check else base


def cpv_base(value: str) -> str | None:
    """Return the eight-digit base of a CPV code or prefix."""

    normalized = normalize_cpv(value)
    if normalized is None:
        token = _CPV_TOKEN_RE.match((value or "").strip())
        if token is None:
            return None
        return token.group(1)
    return normalized.split("-", 1)[0]


@dataclass(frozen=True, slots=True)
class CpvCode:
    """One selectable CPV code with its trilingual product label."""

    code: str
    label_de: str
    label_en: str
    label_ar: str

    @property
    def base(self) -> str:
        return self.code.split("-", 1)[0]

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "base": self.base,
            "label_de": self.label_de,
            "label_en": self.label_en,
            "label_ar": self.label_ar,
        }


@dataclass(frozen=True, slots=True)
class CpvCategory:
    """A CPV product family exposed as one checkbox group."""

    slug: str
    label_de: str
    label_en: str
    label_ar: str
    codes: tuple[CpvCode, ...]
    prefixes: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    search_terms: tuple[str, ...] = ()

    @property
    def code_count(self) -> int:
        return len(self.codes)

    @property
    def bases(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(code.base for code in self.codes))

    @property
    def matching_prefixes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.prefixes, *self.bases)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "label_de": self.label_de,
            "label_en": self.label_en,
            "label_ar": self.label_ar,
            "code_count": self.code_count,
            "prefixes": list(self.matching_prefixes),
            "codes": [code.as_dict() for code in self.codes],
        }


def _code(code: str, label_de: str, label_en: str, label_ar: str) -> CpvCode:
    return CpvCode(code=code, label_de=label_de, label_en=label_en, label_ar=label_ar)


_WASTE_BAGS = CpvCategory(
    slug="waste_bags",
    label_de="Abfall- und Müllsäcke",
    label_en="Waste and refuse bags",
    label_ar="أكياس النفايات والقمامة",
    codes=(
        _code(
            "19640000-4",
            "Müllsäcke und Abfallbeutel aus Kunststoff",
            "Polythene waste and refuse sacks and bags",
            "أكياس النفايات والقمامة المصنوعة من البلاستيك",
        ),
        _code(
            "19641000-1",
            "Abfallbeutel aus Polyethylen",
            "Polythene waste bags",
            "أكياس النفايات من البولي إيثيلين",
        ),
        _code(
            "19642000-8",
            "Müllsäcke aus Papier",
            "Paper refuse sacks",
            "أكياس النفايات الورقية",
        ),
        _code(
            "18931000-4",
            "Reise- und Transportbeutel",
            "Travel and transport bags",
            "حاويات وأكياس السفر",
        ),
        _code(
            "19520000-7",
            "Kunststofferzeugnisse und Verpackungen",
            "Plastic products and packaging",
            "منتجات بلاستيكية وتغليف",
        ),
    ),
    keywords=(
        "müllsack",
        "müllsäcke",
        "müllsäcken",
        "müllbeutel",
        "abfallsack",
        "abfallsäcke",
        "abfallbeutel",
        "abfallbehälter",
        "müllbehälter",
        "waste bag",
        "refuse sack",
        "garbage bag",
    ),
    search_terms=("Müllsäcke", "Müllbeutel", "Abfallsäcke", "Abfallbeutel"),
)

_BAGS_POUCHES = CpvCategory(
    slug="bags_pouches",
    label_de="Beutel und Verpackungstaschen",
    label_en="Bags, pouches and sachets",
    label_ar="الأكياس والجيوب",
    codes=(
        _code(
            "18930000-7",
            "Beutel, Taschen und Lederwaren",
            "Bags, pouches and leather goods",
            "المنتجات الجلدية والحقائب",
        ),
        _code("18932000-1", "Handtaschen", "Handbags", "حقائب اليد"),
        _code("18933000-8", "Koffer und Reisegepäck", "Suitcases and luggage", "حقائب السفر والأمتعة"),
        _code("18934000-5", "Etuis und Futterale", "Cases and covers", "الحافظات والأغطية"),
        _code(
            "18935000-2",
            "Wäschebeutel und Aufbewahrungstaschen",
            "Laundry bags and storage pouches",
            "أكياس الغسيل والتخزين",
        ),
        _code(
            "18936000-9",
            "Netzbeutel und Tragetaschen",
            "Net bags and carrier bags",
            "أكياس الشبك وأكياس الحمل",
        ),
        _code("18937000-6", "Verpackungsbeutel", "Packaging pouches", "أكياس التغليف"),
        _code(
            "18937100-7",
            "Beutel für Verpackungszwecke",
            "Bags for packaging purposes",
            "أكياس لأغراض التغليف",
        ),
    ),
    keywords=(
        "beutel",
        "beuteln",
        "tüte",
        "tüten",
        "tasche",
        "taschen",
        "verpackungsbeutel",
        "verpackungstasche",
        "pouch",
        "sachet",
        "carrier bag",
    ),
    search_terms=("Beutel", "Verpackungsbeutel", "Taschen", "Tragetaschen"),
)

_FILMS_PACKAGING = CpvCategory(
    slug="films_packaging",
    label_de="Folien und Verpackungen",
    label_en="Films and packaging",
    label_ar="الأفلام والتغليف",
    codes=(
        _code("19521000-4", "Folien aus Kunststoff", "Plastic films", "أفلام بلاستيكية"),
        _code("19521100-5", "Folienrollen", "Film rolls", "لفائف الأفلام"),
        _code("19521200-6", "Schrumpffolien", "Shrink films", "أفلام الانكماش"),
        _code("19521300-7", "Stretchfolien", "Stretch films", "أفلام التمدد"),
        _code("19521400-8", "Beutelfolien", "Bag films", "أفلام الأكياس"),
        _code("44617000-8", "Verpackungskartons", "Packaging boxes", "صناديق التغليف"),
    ),
    keywords=(
        "folie",
        "folien",
        "stretchfolie",
        "schrumpffolie",
        "verpackungsfolie",
        "verpackung",
        "verpackungen",
        "packaging",
        "plastic film",
        "stretch film",
    ),
    search_terms=("Folien", "Stretchfolie", "Schrumpffolie", "Verpackungsfolie"),
)

_TAPES_STRAPPING_ROPES = CpvCategory(
    slug="tapes_strapping_ropes",
    label_de="Klebebänder, Umreifung und Seile",
    label_en="Tapes, strapping and ropes",
    label_ar="الأشرطة والتغليف والحبال",
    codes=(
        _code("44424200-0", "Klebebänder und Klebestreifen", "Adhesive tape and tape strips", "أشرطة لاصقة"),
        _code(
            "30192920-6",
            "Klebeband und Abrollgeräte",
            "Correction tape and dispensers",
            "أشرطة التصحيح وموزعاتها",
        ),
        _code(
            "19522000-1",
            "Kunststoff-Gewebe und -Vliese",
            "Plastic fabrics and non-wovens",
            "منتجات بلاستيكية مقواة",
        ),
        _code("39541100-9", "Bindfäden, Schnüre und Seile", "Twine, cordage and ropes", "خيوط وأشرطة وحبال"),
        _code(
            "19512000-8", "Kunststoffseile und -kabel", "Plastic ropes and cables", "حبال وكابلات بلاستيكية"
        ),
        _code(
            "44531510-9", "Drahtseile und Seilzubehör", "Wire ropes and rope fittings", "حبال سلكية وملحقاتها"
        ),
    ),
    keywords=(
        "klebeband",
        "klebebänder",
        "klebestreifen",
        "umreifung",
        "umreifungsband",
        "seil",
        "seile",
        "schnur",
        "schnüre",
        "kabelbinder",
        "strapping",
        "adhesive tape",
        "rope",
        "twine",
    ),
    search_terms=("Klebeband", "Umreifungsband", "Seile", "Kabelbinder"),
)

_TARPAULINS_NETS_CONSTRUCTION = CpvCategory(
    slug="tarpaulins_nets_construction",
    label_de="Planen, Netze und Baustellenbedarf",
    label_en="Tarpaulins, nets and construction supplies",
    label_ar="الأغطية والشبكات ومستلزمات البناء",
    codes=(
        _code("39522530-1", "Planen und Zelte", "Tarpaulins and tents", "الأغطية والخيام"),
        _code("39522540-4", "Abdeckplanen", "Protective tarpaulins", "أغطية الحماية"),
        _code("39541200-0", "Netze", "Nets", "الشبكات"),
        _code(
            "44111540-9",
            "Bauplanen und Schutzabdeckungen",
            "Construction tarpaulins and protective covers",
            "أغطية البناء والحماية",
        ),
        _code(
            "39511100-8",
            "Decken und Schutztextilien",
            "Blankets and protective textiles",
            "البطانيات ومنسوجات الحماية",
        ),
        _code("39224340-3", "Eimer und Behälter", "Buckets and containers", "الدلاء والحاويات"),
    ),
    keywords=(
        "plane",
        "planen",
        "abdeckplane",
        "bauplane",
        "gewebeplane",
        "netz",
        "netze",
        "schutznetz",
        "baustelle",
        "baustellen",
        "tarpaulin",
        "protective cover",
    ),
    search_terms=("Planen", "Abdeckplanen", "Netze", "Bauplanen"),
)

_PPE_SAFETY = CpvCategory(
    slug="ppe_safety",
    label_de="Persönliche Schutzausrüstung",
    label_en="PPE and safety equipment",
    label_ar="معدات الحماية الشخصية",
    codes=(
        _code("18143000-3", "Schutzausrüstung", "Protective gear", "معدات الحماية"),
        _code("18113000-4", "Arbeitskleidung", "Work clothing", "ملابس العمل"),
        _code("18141000-9", "Schutzhandschuhe", "Protective gloves", "قفازات واقية"),
    ),
    keywords=(
        "schutzausrüstung",
        "schutzkleidung",
        "schutzhandschuh",
        "schutzhandschuhe",
        "arbeitshandschuh",
        "arbeitshandschuhe",
        "arbeitskleidung",
        "warnweste",
        "sicherheitsschuh",
        "protective glove",
        "safety glove",
        "ppe",
    ),
    search_terms=("Schutzausrüstung", "Arbeitskleidung", "Schutzhandschuhe", "Handschuhe"),
)

_CLEANING_REINIGUNG = CpvCategory(
    slug="cleaning_reinigung",
    label_de="Reinigung und Hygiene",
    label_en="Cleaning and hygiene",
    label_ar="التنظيف والنظافة",
    codes=(
        _code("90910000-9", "Reinigungsdienste", "Cleaning services", "خدمات التنظيف"),
        _code("90911200-8", "Gebäudereinigung", "Building-cleaning services", "تنظيف المباني"),
        _code("39830000-9", "Reinigungsmittel", "Cleaning products", "مواد التنظيف"),
        _code(
            "33760000-5",
            "Toilettenpapier, Taschentücher, Handtücher",
            "Toilet paper, handkerchiefs and hand towels",
            "ورق التواليت والمناديل والمناشف",
        ),
        _code("33770000-8", "Hygienepapier", "Sanitary paper", "ورق النظافة"),
        _code(
            "33140000-3",
            "Medizinische Verbrauchsmaterialien",
            "Medical consumables",
            "المستلزمات الطبية",
        ),
        _code("39510000-0", "Haushaltstextilien", "Household textiles", "المنسوجات المنزلية"),
        _code(
            "39290000-1",
            "Haushalts- und Einrichtungsartikel",
            "Household and furnishing articles",
            "الأدوات المنزلية والتجهيزات",
        ),
        _code("30190000-7", "Büro- und Schulbedarf", "Office and school supplies", "لوازم المكتب والمدارس"),
        _code("39810000-3", "Duftstoffe und Wachse", "Odoriferous preparations and waxes", "العطور والشموع"),
        _code(
            "39820000-6",
            "Tenside und Oberflächenreiniger",
            "Surface-active agents and surface cleaners",
            "المواد الفعالة سطحياً ومنظفات الأسطح",
        ),
        _code("19520000-7", "Kunststofferzeugnisse", "Plastic products", "منتجات بلاستيكية"),
        _code("19640000-2", "Müllsäcke und Abfallbeutel", "Refuse sacks and bags", "أكياس النفايات والقمامة"),
        _code("18424300-0", "Einweghandschuhe", "Disposable gloves", "القفازات التي تستخدم مرة واحدة"),
        _code("33141420-0", "Chirurgische Handschuhe", "Surgical gloves", "القفازات الجراحية"),
        _code(
            "39224300-7",
            "Besen, Bürsten und Reinigungsgeräte",
            "Brooms, brushes and cleaning equipment",
            "المكانس والفرش وأدوات التنظيف",
        ),
        _code("39525800-6", "Reinigungstücher", "Cleaning cloths", "خرق التنظيف"),
    ),
    prefixes=(
        "9091",
        "3983",
        "3376",
        "3377",
        "3314",
        "3951",
        "3929",
        "3019",
        "3981",
        "3982",
        "1952",
        "1964",
        "184243",
        "331414",
        "392243",
        "395258",
    ),
    keywords=(
        "reinigungsmittel",
        "reinigungs-",
        "hygienematerial",
        "hygienepapier",
        "hygieneartikel",
        "hygienespender",
        "hygiene papier",
        "toilettenpapier",
        "papierhandtuch",
        "papierhandtücher",
        "handtuch",
        "handtücher",
        "wischtuch",
        "putztuch",
        "reinigungstuch",
        "reinigungstücher",
        "microfaser",
        "mopp",
        "papierserviette",
        "serviette",
        "taschentuch",
        "putzmittel",
        "waschmittel",
        "spülmittel",
        "geschirrspül",
        "bodenreiniger",
        "sanitärreiniger",
        "desinfektionsmittel",
        "flächendesinfektion",
        "handdesinfektion",
        "seifenspender",
        "schaumseife",
        "flüssigseife",
        "handseife",
        "einweghandschuh",
        "nitrilhandschuh",
        "latexhandschuh",
        "arbeitshandschuh",
        "schutzhandschuh",
        "handschuh",
        "besen",
        "bürste",
        "eimer",
        "cleaning product",
        "cleaning cloth",
        "cleaning agent",
        "hygiene paper",
        "disposable glove",
    ),
    search_terms=(
        "Reinigung",
        "Hygiene",
        "Reinigungsmittel",
        "Hygienepapier",
        "Desinfektion",
        "Seife",
        "Waschmittel",
        "Verbrauchsmaterial",
    ),
)

CPV_CATEGORIES: tuple[CpvCategory, ...] = (
    _WASTE_BAGS,
    _BAGS_POUCHES,
    _FILMS_PACKAGING,
    _TAPES_STRAPPING_ROPES,
    _TARPAULINS_NETS_CONSTRUCTION,
    _PPE_SAFETY,
    _CLEANING_REINIGUNG,
)
CPV_CATEGORY_BY_SLUG: dict[str, CpvCategory] = {category.slug: category for category in CPV_CATEGORIES}


def _unique_codes(categories: Iterable[CpvCategory]) -> tuple[CpvCode, ...]:
    seen: set[str] = set()
    result: list[CpvCode] = []
    for category in categories:
        for entry in category.codes:
            if entry.base in seen:
                continue
            seen.add(entry.base)
            result.append(entry)
    return tuple(result)


_ALL_CODES = _unique_codes(CPV_CATEGORIES)
_ALL_CATEGORY_PREFIXES = tuple(
    dict.fromkeys(prefix for category in CPV_CATEGORIES for prefix in category.matching_prefixes)
)
_ALL_KEYWORDS = tuple(dict.fromkeys(keyword for category in CPV_CATEGORIES for keyword in category.keywords))
_ALL_SEARCH_TERMS = tuple(
    dict.fromkeys(term for category in CPV_CATEGORIES for term in category.search_terms)
)


def all_cpv_codes() -> tuple[str, ...]:
    """Return every selectable canonical CPV code (deduplicated by base)."""

    return tuple(entry.code for entry in _ALL_CODES)


def all_cpv_bases() -> tuple[str, ...]:
    return tuple(entry.base for entry in _ALL_CODES)


def is_known_cpv(value: str) -> bool:
    """True when the code belongs to one of the configured product families."""

    return category_for_cpv(value) is not None


def category_for_cpv(value: str) -> CpvCategory | None:
    """Return the first category that owns or covers ``value``."""

    base = cpv_base(value)
    if base is None:
        return None
    for category in CPV_CATEGORIES:
        if base in category.bases or any(base.startswith(prefix) for prefix in category.prefixes):
            return category
    return None


def category_slugs_for_cpv(value: str) -> tuple[str, ...]:
    base = cpv_base(value)
    if base is None:
        return ()
    slugs: list[str] = []
    for category in CPV_CATEGORIES:
        if base in category.bases or any(base.startswith(prefix) for prefix in category.prefixes):
            slugs.append(category.slug)
    return tuple(slugs)


def cpv_categories_payload() -> dict[str, Any]:
    """Serializable registry payload for the dashboard filter."""

    return {
        "categories": [category.as_dict() for category in CPV_CATEGORIES],
        "total_codes": len(_ALL_CODES),
        "default_select_all": True,
    }


def split_cpv_values(values: str | Iterable[str] | None) -> tuple[str, ...]:
    """Split repeated/comma-separated query values into clean tokens."""

    if values is None:
        return ()
    items = [values] if isinstance(values, str) else list(values)
    tokens: list[str] = []
    for item in items:
        for token in str(item).replace(";", ",").split(","):
            cleaned = token.strip()
            if cleaned and cleaned not in tokens:
                tokens.append(cleaned)
    return tuple(tokens)


def _normalize_code_token(value: str) -> str:
    raw = (value or "").strip()
    match = _CPV_ANY_RE.fullmatch(raw)
    if match is None:
        raise ValueError(f"invalid CPV code {value!r}")
    digits, check = match.groups()
    return f"{digits}-{check}" if check else digits


@dataclass(frozen=True, slots=True)
class CpvSelection:
    """Resolved CPV selection shared by scrapers, filters and qualification."""

    categories: tuple[str, ...]
    codes: tuple[str, ...]
    prefixes: tuple[str, ...]
    keywords: tuple[str, ...]
    search_terms: tuple[str, ...]
    query_prefixes: tuple[str, ...]
    select_all: bool = False
    explicit: bool = False

    @property
    def is_empty(self) -> bool:
        return self.explicit and not self.codes

    @property
    def matching_prefixes(self) -> tuple[str, ...]:
        return self.prefixes

    @property
    def matching_bases(self) -> frozenset[str]:
        return frozenset(self.prefixes)

    def allows(self, value: str) -> bool:
        base = cpv_base(value)
        if base is None:
            return False
        if self.is_empty:
            return False
        if self.select_all:
            return is_known_cpv(base)
        return any(base == prefix or base.startswith(prefix) for prefix in self.prefixes)

    def matches_text(self, *values: str | None) -> tuple[str, ...]:
        text = " ".join(value for value in values if value).casefold()
        return tuple(keyword for keyword in self.keywords if keyword in text)

    def as_metadata(self) -> dict[str, Any]:
        return {
            "cpv_select_all": self.select_all,
            "cpv_explicit": self.explicit,
            "cpv_categories": list(self.categories),
            "cpv_codes": list(self.codes),
        }


def default_cpv_selection() -> CpvSelection:
    """Select every registry category (the default for ingestion and UI)."""

    return CpvSelection(
        categories=tuple(category.slug for category in CPV_CATEGORIES),
        codes=all_cpv_codes(),
        prefixes=_ALL_CATEGORY_PREFIXES,
        keywords=_ALL_KEYWORDS,
        search_terms=_ALL_SEARCH_TERMS,
        query_prefixes=tuple(dict.fromkeys((*_ALL_CATEGORY_PREFIXES, *all_cpv_bases()))),
        select_all=True,
        explicit=False,
    )


def empty_cpv_selection() -> CpvSelection:
    """An explicit empty selection that deliberately matches nothing."""

    return CpvSelection(
        categories=(),
        codes=(),
        prefixes=(),
        keywords=(),
        search_terms=(),
        query_prefixes=(),
        select_all=False,
        explicit=True,
    )


def _selection_for_categories(categories: Sequence[CpvCategory]) -> CpvSelection:
    codes = _unique_codes(categories)
    prefixes = tuple(
        dict.fromkeys(prefix for category in categories for prefix in category.matching_prefixes)
    )
    return CpvSelection(
        categories=tuple(category.slug for category in categories),
        codes=tuple(entry.code for entry in codes),
        prefixes=prefixes,
        keywords=tuple(dict.fromkeys(keyword for category in categories for keyword in category.keywords)),
        search_terms=tuple(dict.fromkeys(term for category in categories for term in category.search_terms)),
        query_prefixes=tuple(dict.fromkeys((*prefixes, *(entry.base for entry in codes)))),
        select_all=False,
        explicit=True,
    )


def resolve_cpv_selection(
    categories: str | Iterable[str] | None = None,
    codes: str | Iterable[str] | None = None,
    *,
    select_all: bool = False,
    explicit: bool = False,
) -> CpvSelection:
    """Resolve raw category slugs/codes into a reusable selection.

    ``select_all`` wins over individual values.  With no values and
    ``explicit=False`` the default is Select All.  With ``explicit=True`` an
    empty input means "match nothing", which lets the dashboard represent an
    unchecked Select All state.
    """

    category_tokens = split_cpv_values(categories)
    code_tokens = split_cpv_values(codes)
    if select_all or (not category_tokens and not code_tokens and not explicit):
        return default_cpv_selection()
    if not category_tokens and not code_tokens:
        return empty_cpv_selection()

    selected_categories: list[CpvCategory] = []
    for slug in category_tokens:
        category = CPV_CATEGORY_BY_SLUG.get(slug.strip().lower())
        if category is None:
            raise ValueError(f"unknown CPV category {slug!r}")
        if category not in selected_categories:
            selected_categories.append(category)

    selected_codes: list[str] = []
    for token in code_tokens:
        normalized = _normalize_code_token(token)
        base = cpv_base(normalized)
        assert base is not None
        known = next((entry.code for entry in _ALL_CODES if entry.base == base), normalized)
        if known not in selected_codes:
            selected_codes.append(known)

    if category_tokens and not selected_categories:
        return empty_cpv_selection()

    codes = list(_selection_for_categories(selected_categories).codes)
    for code in selected_codes:
        if code not in codes:
            codes.append(code)

    prefixes = list(
        dict.fromkeys(prefix for category in selected_categories for prefix in category.matching_prefixes)
    )
    for code in codes:
        base = cpv_base(code)
        if base is not None and base not in prefixes:
            prefixes.append(base)

    keywords: list[str] = []
    search_terms: list[str] = []
    effective_categories = list(selected_categories)
    for category in selected_categories:
        keywords.extend(category.keywords)
        search_terms.extend(category.search_terms)
    for code in selected_codes:
        category = category_for_cpv(code)
        if category is None:
            continue
        keywords.extend(category.keywords)
        search_terms.extend(category.search_terms)

    return CpvSelection(
        categories=tuple(dict.fromkeys(category.slug for category in effective_categories)),
        codes=tuple(codes),
        prefixes=tuple(prefixes),
        keywords=tuple(dict.fromkeys(keywords)),
        search_terms=tuple(dict.fromkeys(search_terms)),
        query_prefixes=tuple(dict.fromkeys((*prefixes, *(cpv_base(code) or code for code in codes)))),
        select_all=False,
        explicit=True,
    )


def filter_cpv(
    values: list[str] | tuple[str, ...] | Iterable[str],
    selection: CpvSelection | None = None,
) -> tuple[str, ...]:
    """Normalize, deduplicate and retain only CPVs in the active selection."""

    active = selection or default_cpv_selection()
    result: list[str] = []
    for value in values:
        normalized = normalize_cpv(value)
        if normalized is not None and active.allows(normalized) and normalized not in result:
            result.append(normalized)
    return tuple(result)


def selection_from_metadata(metadata: Mapping[str, Any] | None) -> CpvSelection:
    """Rebuild a selection attached to a portal target by the worker."""

    if (
        not metadata
        or "cpv_select_all" not in metadata
        and "cpv_categories" not in metadata
        and "cpv_codes" not in metadata
    ):
        return default_cpv_selection()
    raw_categories = metadata.get("cpv_categories") or ()
    raw_codes = metadata.get("cpv_codes") or ()
    return resolve_cpv_selection(
        raw_categories,
        raw_codes,
        select_all=bool(metadata.get("cpv_select_all", False)),
        explicit=bool(metadata.get("cpv_explicit", True)),
    )


def selection_to_metadata(selection: CpvSelection) -> dict[str, Any]:
    """Metadata keys understood by scraper builders and query rewriters."""

    return {
        **selection.as_metadata(),
        "search_terms": list(selection.search_terms),
        "search_cpv_codes": list(selection.codes),
        "cpv_query_prefixes": list(selection.query_prefixes),
    }
