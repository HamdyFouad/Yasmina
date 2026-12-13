"""Safety-guard tests for the Playwright fixture seed script."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from scripts.seed_e2e import UnsafeSeedDatabaseError, main, require_test_database
from src.config import Settings


def make_settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        app_env="test",
        jwt_secret_key="seed-e2e-guard-jwt-secret-32-bytes",
        api_admin_password="test-admin-password",
    )


@pytest.mark.parametrize(
    "database_name",
    ["yasmina_test_p3", "yasmina_e2e_p16", "yasmina_ci", "yasmina_migration", "yasmina_tmp"],
)
def test_guard_allows_dedicated_test_databases(monkeypatch: pytest.MonkeyPatch, database_name: str) -> None:
    monkeypatch.delenv("YASMINA_TEST_DATABASE_URL", raising=False)
    require_test_database(
        make_settings(f"postgresql+asyncpg://yasmina:yasmina@localhost:5432/{database_name}")
    )


@pytest.mark.parametrize("database_name", ["yasmina", "yasmina_staging", "yasmina_production"])
def test_guard_rejects_dev_staging_and_production(
    monkeypatch: pytest.MonkeyPatch, database_name: str
) -> None:
    monkeypatch.delenv("YASMINA_TEST_DATABASE_URL", raising=False)
    with pytest.raises(UnsafeSeedDatabaseError, match="dedicated test database"):
        require_test_database(
            make_settings(f"postgresql+asyncpg://yasmina:yasmina@localhost:5432/{database_name}")
        )


def test_guard_rejects_an_unset_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YASMINA_TEST_DATABASE_URL", raising=False)
    with pytest.raises(UnsafeSeedDatabaseError, match="without DATABASE_URL"):
        require_test_database(SimpleNamespace(database_url=None))  # type: ignore[arg-type]


def test_guard_accepts_a_database_matching_yasmina_test_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "postgresql+asyncpg://yasmina:secret@localhost:5432/yasmina_scratch"
    monkeypatch.setenv("YASMINA_TEST_DATABASE_URL", url)
    require_test_database(make_settings(url))


def test_main_refuses_dev_database_before_writing_fixtures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = make_settings("postgresql+asyncpg://yasmina:yasmina@localhost:5432/yasmina")
    seeded = False

    async def fake_seed(*args: object, **kwargs: object) -> dict[str, object]:
        nonlocal seeded
        seeded = True
        return {}

    monkeypatch.delenv("YASMINA_TEST_DATABASE_URL", raising=False)
    monkeypatch.setattr("scripts.seed_e2e.get_settings", lambda: settings)
    monkeypatch.setattr("scripts.seed_e2e.seed", fake_seed)
    output = tmp_path / "fixtures.json"

    exit_code = main(["--suffix", "guard-test", "--output", str(output)])

    assert exit_code == 2
    assert seeded is False
    assert not output.exists()
    assert "seed-e2e refused" in capsys.readouterr().err


def test_main_seeds_a_dedicated_test_database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    settings = make_settings("postgresql+asyncpg://yasmina:yasmina@localhost:5432/yasmina_e2e_guard")
    fixtures = {
        "approver": {"username": "e2e-approver-guard", "password": "secret"},
        "admin": {"username": "e2e-admin-guard", "password": "secret"},
        "sales": {"username": "e2e-sales-guard", "password": "secret"},
        "offer_number": "E2E-guard",
        "outbox_offer_number": "E2E-OBX-guard",
        "tender_number": "E2E-TND-guard",
        "quarantine_tender_number": "E2E-QTN-guard",
        "supplier_name": "E2E Hygiene Supplier guard",
        "supplier_quote_reference": "E2E-SQ-guard",
        "supplier_quote_id": "00000000-0000-4000-8000-000000000001",
        "master_customer_name": "E2E Customer guard",
        "customer_name": "E2E Stadt Muster",
        "buyer_reference": "991-03730-19",
        "invoice_net": "100.00",
        "invoice_gross": "119.00",
    }

    async def fake_seed(*args: object, **kwargs: object) -> dict[str, object]:
        return fixtures

    monkeypatch.delenv("YASMINA_TEST_DATABASE_URL", raising=False)
    monkeypatch.setattr("scripts.seed_e2e.get_settings", lambda: settings)
    monkeypatch.setattr("scripts.seed_e2e.seed", fake_seed)
    output = tmp_path / "fixtures.json"

    exit_code = main(["--suffix", "guard", "--output", str(output)])

    assert exit_code == 0
    assert json.loads(output.read_text(encoding="utf-8")) == fixtures
