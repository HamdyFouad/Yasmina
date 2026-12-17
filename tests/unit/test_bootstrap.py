"""Fresh-clone bootstrap CLI and feature-readiness diagnostic tests."""

from __future__ import annotations

from pathlib import Path

import pytest

import scripts.bootstrap as bootstrap


class FakeCommandRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []
        self.invocations: list[tuple[tuple[str, ...], Path | None]] = []

    def __call__(
        self,
        command: list[str] | tuple[str, ...],
        *,
        cwd: Path | None = None,
        env: object | None = None,
    ) -> bootstrap.CommandResult:
        args = tuple(str(part) for part in command)
        self.commands.append(args)
        self.invocations.append((args, cwd))
        if args[:3] == ("git", "rev-parse", "--short"):
            return bootstrap.CommandResult(args, 0, "abc1234\n", "")
        if args and args[0] in {"node", "/bin/node", "npm", "/bin/npm", "docker", "/bin/docker"}:
            return bootstrap.CommandResult(args, 0, "v1.0.0\n", "")
        return bootstrap.CommandResult(args, 0, "", "")


def _template() -> str:
    return (
        "\n".join(
            [
                "APP_ENV=local",
                "COMPANY_NAME=OneEuro",
                "COMPANY_STREET=",
                "COMPANY_POSTAL_CODE=",
                "COMPANY_CITY=Wolfsburg",
                "COMPANY_VAT_ID=",
                "ZOHO_OAUTH_CLIENT_ID=",
                "ZOHO_OAUTH_CLIENT_SECRET=",
                "EMAIL_TOKEN_ENCRYPTION_KEY=",
                "DEEPSEEK_ENABLED=true",
                "DEEPSEEK_API_KEY=",
                "ED25519_APPROVAL_PRIVATE_KEY=",
                "ED25519_APPROVAL_PUBLIC_KEY=",
                "ERPNEXT_ENABLED=true",
                "ERPNEXT_BASE_URL=http://localhost:8080",
                "ERPNEXT_API_KEY=",
                "ERPNEXT_API_SECRET=",
                "SMTP_HOST=",
                "SMTP_FROM_EMAIL=",
                "N8N_WEBHOOK_BASE_URL=http://localhost:5678",
                "N8N_WEBHOOK_HMAC_SECRET=change-me-n8n-hmac",
            ]
        )
        + "\n"
    )


def test_check_only_reports_feature_matrix_without_mutating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / ".env.example").write_text(_template(), encoding="utf-8")
    runner = FakeCommandRunner()
    monkeypatch.setattr(bootstrap, "run_command", runner)
    monkeypatch.setattr(
        bootstrap,
        "detect_extras",
        lambda: {
            "docling": True,
            "pygaeb": True,
            "langchain_openai": True,
            "facturx": True,
            "saxonche": True,
        },
    )
    monkeypatch.setattr(
        bootstrap.shutil,
        "which",
        lambda name: {"node": "/bin/node", "npm": "/bin/npm", "docker": "/bin/docker"}.get(name),
    )
    monkeypatch.delenv("YASMINA_GIT_COMMIT", raising=False)
    for key in (
        "COMPANY_STREET",
        "COMPANY_POSTAL_CODE",
        "COMPANY_VAT_ID",
        "ZOHO_OAUTH_CLIENT_ID",
        "ZOHO_OAUTH_CLIENT_SECRET",
        "EMAIL_TOKEN_ENCRYPTION_KEY",
        "DEEPSEEK_API_KEY",
        "ED25519_APPROVAL_PRIVATE_KEY",
        "ERPNEXT_API_KEY",
        "ERPNEXT_API_SECRET",
        "SMTP_HOST",
        "SMTP_FROM_EMAIL",
        "N8N_WEBHOOK_HMAC_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)

    exit_code = bootstrap.main(["--check-only"], root=tmp_path)
    captured = capsys.readouterr().out

    assert exit_code == 0
    assert "Git commit (git rev-parse --short HEAD): abc1234" in captured
    assert "Python extras: parsing=OK, ai=OK, e-invoicing=OK" in captured
    assert "Feature Readiness Matrix" in captured
    assert "DISABLED Zoho OAuth" in captured
    assert "ZOHO_OAUTH_CLIENT_ID" in captured
    assert "DISABLED DeepSeek AI" in captured
    assert "DEEPSEEK_API_KEY" in captured
    assert "DISABLED Ed25519 Approval" in captured
    assert "ED25519_APPROVAL_PRIVATE_KEY" in captured
    assert "DISABLED Company Address/VAT for E-Invoicing" in captured
    assert "COMPANY_STREET" in captured
    assert "DISABLED ERPNext" in captured
    assert "DISABLED SMTP" in captured
    assert "DISABLED n8n" in captured
    assert "Check-only mode" in captured
    assert not (tmp_path / ".env").exists()
    assert ("git", "rev-parse", "--short", "HEAD") in runner.commands
    assert not any(
        any(part in {"pip", "alembic", "ci", "install", "build"} for part in command)
        for command in runner.commands
    )


def test_feature_matrix_reports_active_features_when_configured() -> None:
    values = {
        "ZOHO_OAUTH_CLIENT_ID": "client-id",
        "ZOHO_OAUTH_CLIENT_SECRET": "client-secret",
        "EMAIL_TOKEN_ENCRYPTION_KEY": "email-key",
        "DEEPSEEK_ENABLED": "true",
        "DEEPSEEK_API_KEY": "deepseek-key",
        "ED25519_APPROVAL_PRIVATE_KEY": "a" * 64,
        "ED25519_APPROVAL_PUBLIC_KEY": "b" * 64,
        "COMPANY_NAME": "OneEuro",
        "COMPANY_STREET": "Wohltbergstr. 21",
        "COMPANY_POSTAL_CODE": "38440",
        "COMPANY_CITY": "Wolfsburg",
        "COMPANY_VAT_ID": "DE123456789",
        "ERPNEXT_ENABLED": "true",
        "ERPNEXT_BASE_URL": "https://erp.example.test",
        "ERPNEXT_API_KEY": "erp-key",
        "ERPNEXT_API_SECRET": "erp-secret",
        "SMTP_HOST": "smtp.example.test",
        "SMTP_FROM_EMAIL": "sales@example.test",
        "N8N_WEBHOOK_BASE_URL": "http://localhost:5678",
        "N8N_WEBHOOK_HMAC_SECRET": "real-hmac-secret",
    }

    rows = bootstrap.build_feature_matrix(values)

    assert [row.name for row in rows] == [
        "Zoho OAuth",
        "DeepSeek AI",
        "Ed25519 Approval",
        "Company Address/VAT for E-Invoicing",
        "ERPNext",
        "SMTP",
        "n8n",
    ]
    assert all(row.active for row in rows)
    rendered = "\n".join(row.render() for row in rows)
    assert "ACTIVE   Zoho OAuth" in rendered
    assert "DISABLED" not in rendered
    assert "client-secret" not in rendered
    assert "deepseek-key" not in rendered


def test_generate_dev_keys_fills_blank_keys_idempotently(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(_template(), encoding="utf-8")

    generated = bootstrap.generate_dev_keys(env_path)

    assert set(generated) == {
        "ED25519_APPROVAL_PRIVATE_KEY",
        "ED25519_APPROVAL_PUBLIC_KEY",
        "EMAIL_TOKEN_ENCRYPTION_KEY",
    }
    values = bootstrap.parse_env_file(env_path)
    assert len(values["ED25519_APPROVAL_PRIVATE_KEY"]) == 64
    assert len(values["ED25519_APPROVAL_PUBLIC_KEY"]) == 64
    assert values["EMAIL_TOKEN_ENCRYPTION_KEY"]
    assert bootstrap.generate_dev_keys(env_path) == []
    assert bootstrap.parse_env_file(env_path) == values

    existing = tmp_path / "existing.env"
    existing.write_text("ED25519_APPROVAL_PRIVATE_KEY=" + "c" * 64 + "\n", encoding="utf-8")
    updated = bootstrap.generate_dev_keys(existing)
    assert "ED25519_APPROVAL_PRIVATE_KEY" not in updated
    assert bootstrap.parse_env_file(existing)["ED25519_APPROVAL_PRIVATE_KEY"] == "c" * 64


def test_bootstrap_runs_frontend_npm_commands_in_the_frontend_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / ".env.example").write_text(_template(), encoding="utf-8")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package-lock.json").write_text("{}", encoding="utf-8")
    runner = FakeCommandRunner()
    monkeypatch.setattr(bootstrap, "run_command", runner)
    monkeypatch.setattr(bootstrap, "distribution_installed", lambda: True)
    monkeypatch.setattr(
        bootstrap,
        "detect_extras",
        lambda: {
            "docling": True,
            "pygaeb": True,
            "langchain_openai": True,
            "facturx": True,
            "saxonche": True,
        },
    )
    monkeypatch.setattr(bootstrap, "ensure_env_file", lambda root: False)
    monkeypatch.setattr(
        bootstrap.shutil,
        "which",
        lambda name: {"node": "C:/bin/node", "npm": "C:/bin/npm", "docker": "C:/bin/docker"}.get(name),
    )

    exit_code = bootstrap.main([], root=tmp_path)

    assert exit_code == 0
    npm_invocations = [
        (args, cwd)
        for args, cwd in runner.invocations
        if args[0] == "C:/bin/npm" and args[1:] in {("ci",), ("run", "build")}
    ]
    assert len(npm_invocations) == 2
    assert all(cwd == tmp_path / "frontend" for _, cwd in npm_invocations)
    assert any(args[1:] == ("run", "build") for args, _ in npm_invocations)
