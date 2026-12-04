"""Central CPV registry and selection tests."""

from __future__ import annotations

from src.scrapers.models import filter_hygiene_cpv, is_hygiene_cpv, match_target_keywords
from src.services.cpv_registry import (
    CPV_CATEGORIES,
    CPV_CATEGORY_BY_SLUG,
    all_cpv_codes,
    category_slugs_for_cpv,
    cpv_categories_payload,
    cpv_search_pattern,
    default_cpv_selection,
    empty_cpv_selection,
    filter_cpv,
    resolve_cpv_selection,
    selection_from_metadata,
    selection_to_metadata,
)


def test_registry_contains_every_requested_category_and_code() -> None:
    expected = {
        "waste_bags": {"19640000", "19641000", "19642000", "18931000", "19520000"},
        "bags_pouches": {
            "18930000",
            "18932000",
            "18933000",
            "18934000",
            "18935000",
            "18936000",
            "18937000",
            "18937100",
        },
        "films_packaging": {"19521000", "19521100", "19521200", "19521300", "19521400", "44617000"},
        "tapes_strapping_ropes": {
            "44424200",
            "30192920",
            "19522000",
            "39541100",
            "19512000",
            "44531510",
        },
        "tarpaulins_nets_construction": {
            "39522530",
            "39522540",
            "39541200",
            "44111540",
            "39511100",
            "39224340",
        },
        "ppe_safety": {"18143000", "18113000", "18141000"},
        "cleaning_reinigung": {
            "90910000",
            "90911200",
            "39830000",
            "33760000",
            "33770000",
            "33140000",
            "39510000",
            "39290000",
            "30190000",
            "39810000",
            "39820000",
            "19520000",
            "19640000",
            "18424300",
            "33141420",
            "39224300",
            "39525800",
        },
    }
    assert set(CPV_CATEGORY_BY_SLUG) == set(expected)
    for slug, bases in expected.items():
        category = CPV_CATEGORY_BY_SLUG[slug]
        assert {code.base for code in category.codes} == bases
        assert category.label_de and category.label_en and category.label_ar
        for code in category.codes:
            assert code.label_de and code.label_en and code.label_ar


def test_registry_payload_is_dashboard_ready() -> None:
    payload = cpv_categories_payload()
    assert payload["default_select_all"] is True
    assert payload["total_codes"] == len(all_cpv_codes())
    assert len(payload["categories"]) == len(CPV_CATEGORIES)
    first = payload["categories"][0]
    assert first["code_count"] == len(first["codes"])
    assert {"code", "base", "label_de", "label_en", "label_ar"} <= set(first["codes"][0])


def test_default_selection_covers_legacy_cleaning_codes_and_check_digit_variants() -> None:
    selection = default_cpv_selection()
    for code in (
        "90910000-9",
        "39830000-9",
        "19640000-2",
        "19640000-4",
        "18424300-0",
        "39525800-6",
    ):
        assert selection.allows(code)
    match = resolve_cpv_selection(["cleaning_reinigung"])
    assert match.allows("19641000-1")  # 1964 prefix family
    assert match.allows("33761000-2")  # 3376 prefix family
    assert not match.allows("18143000-3")


def test_category_selection_narrows_codes_and_keywords() -> None:
    selection = resolve_cpv_selection(["ppe_safety"])
    assert selection.categories == ("ppe_safety",)
    assert selection.allows("18141000-9")
    assert not selection.allows("19640000-4")
    assert selection.matches_text("Lieferung von Schutzhandschuhen")
    assert not selection.matches_text("Reinigungspapier")


def test_code_selection_accepts_base_and_check_digit_forms() -> None:
    selection = resolve_cpv_selection(codes=["19640000"])
    assert selection.allows("19640000-2")
    assert selection.allows("19640000-4")
    assert not selection.allows("19641000-1")
    assert selection.codes == ("19640000-4",)


def test_explicit_empty_selection_matches_nothing() -> None:
    selection = resolve_cpv_selection(explicit=True)
    assert selection.is_empty
    assert selection == empty_cpv_selection()
    assert filter_cpv(("19640000-4",), selection) == ()


def test_filter_helpers_follow_the_selection() -> None:
    selection = resolve_cpv_selection(["waste_bags"])
    assert filter_cpv(("19640000-2", "18143000-3", "19640000-2"), selection) == ("19640000-2",)
    assert filter_hygiene_cpv(("19640000-2", "18143000-3"), selection) == ("19640000-2",)
    assert is_hygiene_cpv("19640000-2", selection)
    assert not is_hygiene_cpv("18143000-3", selection)
    assert match_target_keywords("Müllsäcke und Abfallbeutel", selection=selection)


def test_cpv_categories_map_to_registry_slugs() -> None:
    assert category_slugs_for_cpv("19640000-4") == ("waste_bags", "cleaning_reinigung")
    assert category_slugs_for_cpv("18143000-3") == ("ppe_safety",)
    assert category_slugs_for_cpv("45442100-8") == ()


def test_metadata_roundtrip_preserves_a_custom_selection() -> None:
    original = resolve_cpv_selection(["films_packaging"], ["18143000-3"])
    restored = selection_from_metadata(selection_to_metadata(original))
    assert restored.categories == original.categories
    assert restored.codes == original.codes
    assert restored.allows("19521200-6")
    assert restored.allows("18143000-3")
    assert not restored.allows("19640000-4")


def test_worker_selection_defaults_to_all_and_honours_explicit_categories() -> None:
    from src.config import Settings
    from src.worker import _cpv_selection

    settings = Settings(_env_file=None, database_url=None)
    default = _cpv_selection(settings)
    assert default.select_all is True
    assert default.categories == tuple(category.slug for category in CPV_CATEGORIES)

    narrowed = _cpv_selection(settings, ["ppe_safety"])
    assert narrowed.select_all is False
    assert narrowed.categories == ("ppe_safety",)
    assert narrowed.codes == ("18143000-3", "18113000-4", "18141000-9")

    by_code = _cpv_selection(settings, codes=["19640000"])
    assert by_code.select_all is False
    assert by_code.codes == ("19640000-4",)


def test_cpv_search_pattern_matches_ted_expert_search_syntax() -> None:
    assert cpv_search_pattern("1964") == "1964*"
    assert cpv_search_pattern("184243") == "184243*"
    assert cpv_search_pattern("9091*") == "9091*"
    assert cpv_search_pattern("19641000-1") == "19641000"
    assert cpv_search_pattern("19641000", broaden_exact=True) == "196410*"
    assert cpv_search_pattern("39830000-9", broaden_exact=True) == "398300*"
    assert cpv_search_pattern("") is None
