"""Runtime parity diagnostics / system-info feature-flag tests."""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.config import Settings
from src.services.approval_service import generate_keypair
from src.services.system_diagnostics import (
    alembic_expected_head,
    app_version,
    build_feature_flags,
    collect_system_info,
    git_commit_info,
    seller_profile_complete,
    startup_feature_summary,
)

REQUIRED_FLAGS = {
    "zoho_oauth_configured",
    "deepseek_configured",
    "ed25519_configured",
    "seller_profile_complete",
    "parsing_extras_installed",
    "einvoicing_extras_installed",
    "alembic_head_synced",
}


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "database_url": None,
        "app_env": "test",
        "jwt_secret_key": "diagnostics-jwt-secret-with-at-least-32-bytes",
        "api_admin_password": "test-admin-password",
    }
    values.update(overrides)
    return Settings(**values)


def test_feature_flags_report_missing_configuration_as_booleans() -> None:
    settings = make_settings()
    flags = build_feature_flags(
        settings,
        extras={
            "docling": False,
            "pygaeb": False,
            "langchain_openai": False,
            "facturx": False,
            "saxonche": False,
        },
        alembic_synced=False,
    )

    assert set(flags) >= REQUIRED_FLAGS
    assert all(isinstance(value, bool) for value in flags.values())
    assert flags["zoho_oauth_configured"] is False
    assert flags["deepseek_configured"] is False
    assert flags["ed25519_configured"] is False
    assert flags["seller_profile_complete"] is False
    assert flags["parsing_extras_installed"] is False
    assert flags["einvoicing_extras_installed"] is False
    assert flags["alembic_head_synced"] is False
    assert seller_profile_complete(settings) is False


def test_feature_flags_report_configured_features_without_secrets() -> None:
    private_key, public_key = generate_keypair()
    settings = make_settings(
        zoho_oauth_client_id="zoho-client-id",
        zoho_oauth_client_secret="super-secret-zoho",
        email_token_encryption_key="super-secret-email-key",
        deepseek_enabled=True,
        deepseek_api_key="super-secret-deepseek",
        ed25519_approval_private_key=private_key,
        ed25519_approval_public_key=public_key,
        company_name="OneEuro",
        company_street="Wohltbergstr. 21",
        company_postal_code="38440",
        company_city="Wolfsburg",
        company_vat_id="DE123456789",
        erpnext_enabled=True,
        erpnext_base_url="https://erp.example.test",
        erpnext_api_key="super-secret-erp-key",
        erpnext_api_secret="super-secret-erp-secret",
        smtp_host="smtp.example.test",
        smtp_from_email="sales@example.test",
        n8n_webhook_base_url="http://localhost:5678",
        n8n_webhook_hmac_secret="super-secret-n8n",
    )
    extras = {
        "docling": True,
        "pygaeb": True,
        "langchain_openai": True,
        "facturx": True,
        "saxonche": True,
    }

    flags = build_feature_flags(settings, extras=extras, alembic_synced=True)
    payload = json.dumps(flags)

    assert set(flags) >= REQUIRED_FLAGS
    assert all(flags[name] is True for name in REQUIRED_FLAGS)
    assert flags["ai_extras_installed"] is True
    assert flags["company_vat_configured"] is True
    assert flags["email_token_encryption_configured"] is True
    assert flags["erpnext_configured"] is True
    assert flags["smtp_configured"] is True
    assert flags["n8n_configured"] is True
    assert "super-secret" not in payload
    assert "zoho-client-id" not in payload


@pytest.mark.asyncio
async def test_collect_system_info_reports_commit_version_and_alembic_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YASMINA_GIT_COMMIT", "abcdef1234567890")
    expected = alembic_expected_head()
    assert expected is not None

    class FakeResult:
        def scalar_one_or_none(self) -> str:
            return expected

    class FakeSession:
        async def execute(self, statement: object) -> FakeResult:
            return FakeResult()

    settings = make_settings()
    info = await collect_system_info(settings, session=FakeSession())  # type: ignore[arg-type]
    payload = json.dumps(info)
    features = info["features"]
    assert isinstance(features, dict)

    assert info["git_commit"] == "abcdef1"
    assert info["git_commit_full"] == "abcdef1234567890"
    assert info["app_version"] == app_version()
    assert info["alembic_expected_head"] == expected
    assert info["alembic_current_version"] == expected
    assert features["alembic_head_synced"] is True
    for name in REQUIRED_FLAGS:
        assert name in features
        assert isinstance(features[name], bool)
        assert info[name] is features[name]
    assert "api_admin_password" not in payload
    assert "jwt_secret_key" not in payload


async def test_collect_system_info_handles_unavailable_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YASMINA_GIT_COMMIT", "1234567")
    info = await collect_system_info(make_settings(), session=None)
    assert info["git_commit"] == "1234567"
    assert info["alembic_current_version"] is None
    assert info["features"]["alembic_head_synced"] is False  # type: ignore[index]


def test_startup_summary_excludes_db_only_alembic_flag() -> None:
    summary = startup_feature_summary(make_settings())
    assert "alembic_head_synced" not in summary
    assert REQUIRED_FLAGS - {"alembic_head_synced"} <= set(summary)
    assert all(isinstance(value, bool) for value in summary.values())


def test_git_commit_info_prefers_environment_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YASMINA_GIT_COMMIT", "0123456789abcdef")
    assert git_commit_info() == ("0123456", "0123456789abcdef")
    monkeypatch.delenv("YASMINA_GIT_COMMIT", raising=False)
    monkeypatch.setenv("GIT_COMMIT", "fedcba")
    assert git_commit_info() == ("fedcba", "fedcba")


def test_seller_profile_complete_requires_the_four_address_fields() -> None:
    complete = make_settings(
        company_name="OneEuro",
        company_street="Wohltbergstr. 21",
        company_postal_code="38440",
        company_city="Wolfsburg",
    )
    assert seller_profile_complete(complete) is True
    missing = complete.model_copy(update={"company_street": "   ", "company_postal_code": None})
    assert seller_profile_complete(missing) is False
