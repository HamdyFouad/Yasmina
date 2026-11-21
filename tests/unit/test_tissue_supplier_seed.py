"""Validate the curated 40-supplier tissue seed dataset."""

from __future__ import annotations

from collections import Counter

from scripts.seed_tissue_suppliers import SUPPLIERS


def test_tissue_seed_has_expected_size_and_status_mix() -> None:
    assert len(SUPPLIERS) == 40
    assert sum(1 for supplier in SUPPLIERS if supplier.is_active) == 39

    inactive = [supplier for supplier in SUPPLIERS if not supplier.is_active]
    assert [supplier.name for supplier in inactive] == ["WEPA Poland Office (Rzeszów)"]


def test_tissue_seed_has_profile_contact_and_country_data() -> None:
    assert all(supplier.website for supplier in SUPPLIERS)
    assert all(supplier.product_categories for supplier in SUPPLIERS)
    assert all(supplier.contacts for supplier in SUPPLIERS)
    assert all(supplier.contacts[0].is_primary for supplier in SUPPLIERS)
    assert sum(1 for supplier in SUPPLIERS if supplier.contacts[0].email or supplier.contacts[0].phone) >= 37

    countries = Counter(supplier.country_code for supplier in SUPPLIERS)
    assert countries == {
        "DE": 15,
        "ES": 1,
        "HU": 1,
        "IE": 1,
        "PL": 21,
        "PT": 1,
    }
    assert all(len(supplier.country_code) == 2 for supplier in SUPPLIERS)
    assert all(supplier.website is None or supplier.website.startswith("https://") for supplier in SUPPLIERS)
    assert all(len(supplier.website or "") <= 500 for supplier in SUPPLIERS)
    assert all(len(supplier.product_categories) <= 20 for supplier in SUPPLIERS)
    assert all(
        category.replace("_", "").isalnum() and category == category.lower()
        for supplier in SUPPLIERS
        for category in supplier.product_categories
    )


def test_tissue_seed_preserves_the_requested_merges_and_classification() -> None:
    by_name = {supplier.name: supplier for supplier in SUPPLIERS}

    assert len(by_name["POL-MAK SP. Z O.O."].contacts) == 3
    assert by_name["POL-MAK SP. Z O.O."].phone == "+48 61 654 55 10"
    assert len(by_name["HANKE TISSUE Sp. z o.o."].contacts) == 3
    assert len(by_name["GŁUCHOŁASKIE ZAKŁADY PAPIERNICZE (GZP)"].contacts) == 2
    assert by_name["GŁUCHOŁASKIE ZAKŁADY PAPIERNICZE (GZP)"].city == "Głuchołazy"
    assert len(by_name["ARCTIC PAPER KOSTRZYN"].contacts) == 2

    arctic = by_name["ARCTIC PAPER KOSTRZYN"]
    assert arctic.product_categories == ("graphical_paper", "packaging_paper")
    assert "toilet_paper" not in arctic.product_categories
    assert by_name["WEPA Poland Office (Rzeszów)"].is_active is False
    assert by_name["WEPA PROFESSIONAL PIECHOWICE S.A."].is_active is True
    assert "waste_bags" in by_name["ABENA"].product_categories
    assert "paper_towels" in by_name["ABENA"].product_categories
    assert "waste_bags" in by_name["RAJA / RAJAPACK"].product_categories
    assert "paper_towels" in by_name["RAJA / RAJAPACK"].product_categories
    assert any("اطلب" in (supplier.notes or "") for supplier in SUPPLIERS)
