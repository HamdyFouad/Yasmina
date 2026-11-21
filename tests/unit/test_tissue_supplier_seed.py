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
        "DE": 12,
        "DK": 1,
        "ES": 1,
        "EU": 1,
        "HU": 1,
        "PL": 21,
        "PT": 1,
        "SE": 2,
    }
    assert all(len(supplier.country_code) == 2 for supplier in SUPPLIERS)
    assert all(supplier.website is None or supplier.website.startswith("https://") for supplier in SUPPLIERS)
