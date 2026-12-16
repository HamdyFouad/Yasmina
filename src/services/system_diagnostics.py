"""Runtime parity diagnostics: git/app version and non-secret feature flags.

Used by the startup feature log and the admin-only ``GET
/api/v1/ops/system-info`` endpoint so a clone immediately reveals stale code,
missing optional extras or missing ``.env`` configuration. Values are boolean
or non-secret metadata only; secret material is never returned or logged.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.services.subprocess_utils import windows_no_window_kwargs

__all__ = [
    "alembic_expected_head",
    "app_version",
    "build_feature_flags",
    "collect_system_info",
    "current_alembic_version",
    "detect_extras",
    "git_commit_info",
    "seller_profile_complete",
    "startup_feature_summary",
]

_ROOT = Path(__file__).resolve().parents[2]
_REQUIRED_MODULES = ("docling", "pygaeb", "langchain_openai", "facturx", "saxonche")


def detect_extras() -> dict[str, bool]:
    """Return installed/missing flags for the optional Python extras."""

    result: dict[str, bool] = {}
    for module in _REQUIRED_MODULES:
        try:
            result[module] = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            result[module] = False
    return result


def app_version() -> str:
    """Return the installed Yasmina package version."""

    try:
        return importlib.metadata.version("yasmina")
    except importlib.metadata.PackageNotFoundError:
        return "0.1.0"


@lru_cache(maxsize=4)
def _git_commit_from_repo(root_text: str) -> tuple[str, str]:
    root = Path(root_text)
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
            **windows_no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown", "unknown"
    if completed.returncode != 0:
        return "unknown", "unknown"
    full = completed.stdout.strip().splitlines()[0] if completed.stdout.strip() else ""
    if not full:
        return "unknown", "unknown"
    return full[:7], full


def git_commit_info(root: Path | None = None) -> tuple[str, str]:
    """Return ``(short_commit, full_commit)`` from env or local git metadata."""

    for variable in ("YASMINA_GIT_COMMIT", "GIT_COMMIT"):
        configured = os.getenv(variable, "").strip()
        if configured:
            return configured[:7], configured
    return _git_commit_from_repo(str((root or _ROOT).resolve()))


def seller_profile_complete(settings: Settings) -> bool:
    """Whether the required seller address fields are configured."""

    for value in (
        settings.company_name,
        settings.company_street,
        settings.company_postal_code,
        settings.company_city,
    ):
        if not isinstance(value, str) or not value.strip():
            return False
    return True


def _secret_present(secret: Any) -> bool:
    if secret is None:
        return False
    getter = getattr(secret, "get_secret_value", None)
    value = getter() if callable(getter) else str(secret)
    return bool(str(value).strip())


def build_feature_flags(
    settings: Settings,
    *,
    extras: dict[str, bool] | None = None,
    alembic_synced: bool = False,
) -> dict[str, bool]:
    """Return onboarding/parity feature flags (boolean only, never secrets)."""

    resolved_extras = detect_extras() if extras is None else extras
    smtp_configured = bool(
        (settings.smtp_host or "").strip()
        and ((settings.smtp_from_email or "").strip() or (settings.smtp_username or "").strip())
    )
    n8n_configured = bool(
        (settings.n8n_webhook_base_url or "").strip() and _secret_present(settings.n8n_webhook_hmac_secret)
    )
    erpnext_configured = bool(
        settings.erpnext_enabled
        and (settings.erpnext_base_url or "").strip()
        and _secret_present(settings.erpnext_api_key)
        and _secret_present(settings.erpnext_api_secret)
    )
    return {
        "zoho_oauth_configured": bool(settings.zoho_oauth_configured),
        "deepseek_configured": bool(settings.deepseek_enabled and _secret_present(settings.deepseek_api_key)),
        "ed25519_configured": bool(
            settings.ed25519_approval_public_key and settings.ed25519_approval_private_key
        ),
        "seller_profile_complete": seller_profile_complete(settings),
        "parsing_extras_installed": bool(resolved_extras.get("docling") and resolved_extras.get("pygaeb")),
        "einvoicing_extras_installed": bool(
            resolved_extras.get("facturx") and resolved_extras.get("saxonche")
        ),
        "alembic_head_synced": bool(alembic_synced),
        "ai_extras_installed": bool(resolved_extras.get("langchain_openai")),
        "company_vat_configured": bool((settings.company_vat_id or "").strip()),
        "email_token_encryption_configured": _secret_present(settings.email_token_encryption_key),
        "approval_signing_configured": bool(settings.ed25519_approval_private_key),
        "erpnext_configured": erpnext_configured,
        "smtp_configured": smtp_configured,
        "n8n_configured": n8n_configured,
    }


def startup_feature_summary(settings: Settings) -> dict[str, bool]:
    """Feature flags logged at API startup (DB migration state checked on demand)."""

    flags = build_feature_flags(settings, extras=detect_extras(), alembic_synced=False)
    flags.pop("alembic_head_synced", None)
    return flags


@lru_cache(maxsize=4)
def _expected_head_for_root(root_text: str) -> str | None:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        root = Path(root_text)
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "alembic"))
        return ScriptDirectory.from_config(config).get_current_head()
    except Exception:
        return None


def alembic_expected_head(root: Path | None = None) -> str | None:
    """Return the revision head present in the local alembic/versions tree."""

    return _expected_head_for_root(str((root or _ROOT).resolve()))


async def current_alembic_version(session: AsyncSession | None) -> str | None:
    """Read ``alembic_version.version_num`` without failing on missing DB state."""

    if session is None:
        return None
    try:
        result = await session.execute(text("SELECT version_num FROM alembic_version LIMIT 1"))
        value = result.scalar_one_or_none()
    except Exception:
        return None
    return str(value) if value is not None else None


async def collect_system_info(
    settings: Settings,
    *,
    session: AsyncSession | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Build the full version/feature parity payload for diagnostics."""

    short_commit, full_commit = git_commit_info(root)
    expected_head = alembic_expected_head(root)
    current_head = await current_alembic_version(session)
    alembic_synced = bool(expected_head and current_head == expected_head)
    flags = build_feature_flags(
        settings,
        extras=detect_extras(),
        alembic_synced=alembic_synced,
    )
    return {
        "status": "ok",
        "git_commit": short_commit,
        "git_commit_full": full_commit,
        "commit": short_commit,
        "app_version": app_version(),
        "version": app_version(),
        "alembic_expected_head": expected_head,
        "alembic_current_version": current_head,
        "features": flags,
        **flags,
    }
