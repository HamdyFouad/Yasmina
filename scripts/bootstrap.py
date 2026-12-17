"""Reproducible one-command bootstrap for a fresh Yasmina clone.

The script is deliberately safe to run repeatedly: it never deletes database
data, never overwrites existing non-placeholder secrets, installs only missing
Python extras, applies Alembic migrations, optionally seeds the tracked public
datasets and builds the React dashboard.

Examples::

    python scripts/bootstrap.py --with-seed --generate-dev-keys
    python scripts/bootstrap.py --check-only
    python scripts/bootstrap.py --skip-frontend
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import os
import platform
import secrets
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.services.subprocess_utils import windows_no_window_kwargs

__all__ = [
    "CommandResult",
    "FeatureRow",
    "build_feature_matrix",
    "detect_extras",
    "ensure_company_profile",
    "ensure_env_file",
    "generate_dev_keys",
    "main",
    "parse_env_file",
    "run_command",
]

PIP_EXTRAS = ".[dev,parsing,ai,e-invoicing]"
EXTRA_MODULES: dict[str, tuple[str, ...]] = {
    "parsing": ("docling", "pygaeb"),
    "ai": ("langchain_openai",),
    "e-invoicing": ("facturx", "saxonche"),
}
REQUIRED_MODULES = ("docling", "pygaeb", "langchain_openai", "facturx", "saxonche")


@dataclass(frozen=True, slots=True)
class CommandResult:
    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class FeatureRow:
    name: str
    active: bool
    reason: str

    def render(self) -> str:
        status = "ACTIVE" if self.active else "DISABLED"
        suffix = f" — {self.reason}" if self.reason else ""
        return f"  {status:<8} {self.name}{suffix}"


def run_command(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    """Run a child process silently (no Windows console popup)."""

    args = [str(part) for part in command]
    try:
        completed = subprocess.run(
            args,
            cwd=str(cwd) if cwd is not None else None,
            env=dict(env) if env is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            **windows_no_window_kwargs(),
        )
    except OSError as exc:
        return CommandResult(tuple(args), 127, "", str(exc))
    return CommandResult(tuple(args), completed.returncode, completed.stdout or "", completed.stderr or "")


def _command_for(executable: str, *args: str) -> list[str]:
    return [str(executable), *args]


def _tool_version(name: str, *, root: Path) -> tuple[bool, str]:
    executable = shutil.which(name)
    if executable is None:
        return False, "not found on PATH"
    result = run_command(_command_for(executable, "--version"), cwd=root)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        return True, detail[0] if detail else f"found at {executable}"
    text = (result.stdout or result.stderr).strip().splitlines()
    return True, text[0] if text else f"found at {executable}"


def git_short_head(root: Path) -> str:
    result = run_command(["git", "rev-parse", "--short", "HEAD"], cwd=root)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip().splitlines()[0]
    return "unknown"


def module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def detect_extras() -> dict[str, bool]:
    return {name: module_available(name) for name in REQUIRED_MODULES}


def distribution_installed() -> bool:
    try:
        importlib.metadata.distribution("yasmina")
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


def _extra_groups(status: Mapping[str, bool]) -> dict[str, bool]:
    return {
        group: all(status.get(module, False) for module in modules)
        for group, modules in EXTRA_MODULES.items()
    }


def _missing_modules(status: Mapping[str, bool]) -> list[str]:
    return [name for name in REQUIRED_MODULES if not status.get(name, False)]


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv file without requiring pydantic-settings."""

    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = raw_value.strip()
        if value[:1] in {'"', "'"} and len(value) >= 2 and value[-1] == value[0]:
            value = value[1:-1]
        else:
            marker = value.find(" #")
            if marker >= 0:
                value = value[:marker].rstrip()
        values[key] = value
    return values


def effective_env(root: Path, *, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Load .env (or .env.example when absent) with process environment overrides."""

    values: dict[str, str] = {}
    actual = root / ".env"
    template = root / ".env.example"
    if actual.is_file():
        values.update(parse_env_file(actual))
    elif template.is_file():
        values.update(parse_env_file(template))
    source = os.environ if environ is None else environ
    for key, value in source.items():
        if key.isupper():
            values[key] = value
    return values


def _value_present(values: Mapping[str, str], key: str, *, reject_placeholder: bool = True) -> bool:
    value = str(values.get(key, "")).strip()
    if not value:
        return False
    return not (reject_placeholder and value.startswith("change-me"))


def _missing_keys(
    values: Mapping[str, str],
    keys: Sequence[str],
    *,
    reject_placeholder: bool = True,
) -> list[str]:
    return [key for key in keys if not _value_present(values, key, reject_placeholder=reject_placeholder)]


def build_feature_matrix(values: Mapping[str, str]) -> list[FeatureRow]:
    """Compute ACTIVE/DISABLED readiness rows from effective environment keys."""

    rows: list[FeatureRow] = []

    zoho_required = (
        "ZOHO_OAUTH_CLIENT_ID",
        "ZOHO_OAUTH_CLIENT_SECRET",
        "EMAIL_TOKEN_ENCRYPTION_KEY",
    )
    zoho_missing = _missing_keys(values, zoho_required)
    rows.append(
        FeatureRow(
            "Zoho OAuth",
            not zoho_missing,
            f"missing: {', '.join(zoho_missing)}" if zoho_missing else "configured",
        )
    )

    deepseek_enabled = str(values.get("DEEPSEEK_ENABLED", "true")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    if not deepseek_enabled:
        rows.append(FeatureRow("DeepSeek AI", False, "DEEPSEEK_ENABLED=false"))
    elif not _value_present(values, "DEEPSEEK_API_KEY"):
        rows.append(FeatureRow("DeepSeek AI", False, "missing: DEEPSEEK_API_KEY"))
    else:
        rows.append(FeatureRow("DeepSeek AI", True, "configured"))

    ed25519_missing = _missing_keys(values, ("ED25519_APPROVAL_PRIVATE_KEY",))
    rows.append(
        FeatureRow(
            "Ed25519 Approval",
            not ed25519_missing,
            f"missing: {', '.join(ed25519_missing)} (public key is derived)"
            if ed25519_missing
            else "configured",
        )
    )

    seller_required = (
        "COMPANY_NAME",
        "COMPANY_STREET",
        "COMPANY_POSTAL_CODE",
        "COMPANY_CITY",
        "COMPANY_VAT_ID",
    )
    seller_missing = _missing_keys(values, seller_required, reject_placeholder=False)
    rows.append(
        FeatureRow(
            "Company Address/VAT for E-Invoicing",
            not seller_missing,
            f"missing: {', '.join(seller_missing)}" if seller_missing else "configured",
        )
    )

    erpnext_enabled = str(values.get("ERPNEXT_ENABLED", "true")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    if not erpnext_enabled:
        rows.append(FeatureRow("ERPNext", False, "ERPNEXT_ENABLED=false"))
    else:
        erpnext_missing = _missing_keys(
            values,
            ("ERPNEXT_BASE_URL", "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET"),
        )
        rows.append(
            FeatureRow(
                "ERPNext",
                not erpnext_missing,
                f"missing: {', '.join(erpnext_missing)}" if erpnext_missing else "configured",
            )
        )

    smtp_missing: list[str] = []
    if not _value_present(values, "SMTP_HOST", reject_placeholder=False):
        smtp_missing.append("SMTP_HOST")
    if not (
        _value_present(values, "SMTP_FROM_EMAIL", reject_placeholder=False)
        or _value_present(values, "SMTP_USERNAME", reject_placeholder=False)
    ):
        smtp_missing.append("SMTP_FROM_EMAIL or SMTP_USERNAME")
    rows.append(
        FeatureRow(
            "SMTP",
            not smtp_missing,
            f"missing: {', '.join(smtp_missing)}" if smtp_missing else "configured",
        )
    )

    n8n_missing = _missing_keys(values, ("N8N_WEBHOOK_BASE_URL", "N8N_WEBHOOK_HMAC_SECRET"))
    rows.append(
        FeatureRow(
            "n8n",
            not n8n_missing,
            f"missing: {', '.join(n8n_missing)}" if n8n_missing else "configured",
        )
    )
    return rows


def print_feature_matrix(rows: Sequence[FeatureRow], *, output: Any = print) -> None:
    output("Feature Readiness Matrix")
    for row in rows:
        output(row.render())


def print_extras(status: Mapping[str, bool], *, output: Any = print) -> None:
    missing = _missing_modules(status)
    groups = _extra_groups(status)
    summary = ", ".join(f"{group}={'OK' if available else 'MISSING'}" for group, available in groups.items())
    output(f"Python extras: {summary}")
    if missing:
        output(f"  Missing modules: {', '.join(missing)}")
        output(f'  Install with: python -m pip install -e "{PIP_EXTRAS}"')
    else:
        output("  Required extras (docling, pygaeb, langchain_openai, facturx, saxonche): OK")


def ensure_env_file(root: Path) -> bool:
    """Create .env from .env.example when missing; never overwrite."""

    env_path = root / ".env"
    template_path = root / ".env.example"
    if env_path.exists() or not template_path.is_file():
        return False
    shutil.copyfile(template_path, env_path)
    return True


def _is_blank_or_placeholder(value: str) -> bool:
    cleaned = value.strip().strip("'\"")
    return not cleaned or cleaned.startswith("change-me")


def update_env_values(path: Path, updates: Mapping[str, str]) -> list[str]:
    """Fill only missing/blank/placeholder keys in a dotenv file idempotently."""

    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    existing: dict[str, tuple[int, str]] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        existing[key] = (index, stripped.split("=", 1)[1])
    updated: list[str] = []
    for key, value in updates.items():
        current = existing.get(key)
        if current is not None:
            index, raw_value = current
            if not _is_blank_or_placeholder(raw_value):
                continue
            lines[index] = f"{key}={value}"
            updated.append(key)
        else:
            lines.append(f"{key}={value}")
            updated.append(key)
    if updated or not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return updated


def generate_dev_keys(env_path: Path) -> list[str]:
    """Generate local non-production Ed25519 + email-token keys into .env."""

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private_key = Ed25519PrivateKey.generate()
    private_hex = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    ).hex()
    public_hex = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        .hex()
    )
    updates = {
        "ED25519_APPROVAL_PRIVATE_KEY": private_hex,
        "ED25519_APPROVAL_PUBLIC_KEY": public_hex,
        "EMAIL_TOKEN_ENCRYPTION_KEY": secrets.token_urlsafe(48),
    }
    return update_env_values(env_path, updates)


async def _ensure_company_profile_async() -> str:
    from src.config import get_settings
    from src.db import dispose_engine, get_session_factory
    from src.repositories.tender_qualification_repository import CompanyProfileRepository

    settings = get_settings()
    factory = get_session_factory(settings)
    try:
        async with factory() as session:
            profile = await CompanyProfileRepository(session).get()
            return f"id={profile.id} version={profile.version}"
    finally:
        await dispose_engine()


def ensure_company_profile(root: Path) -> str:
    """Ensure the default company capability profile row exists."""

    import asyncio

    previous_cwd = Path.cwd()
    try:
        if previous_cwd != root:
            os.chdir(root)
        return asyncio.run(_ensure_company_profile_async())
    finally:
        if previous_cwd != root:
            os.chdir(previous_cwd)


def _print_prerequisites(root: Path, *, output: Any = print) -> dict[str, Any]:
    commit = git_short_head(root)
    python_ok = sys.version_info >= (3, 11)
    node_ok, node_detail = _tool_version("node", root=root)
    npm_ok, npm_detail = _tool_version("npm", root=root)
    docker_ok, docker_detail = _tool_version("docker", root=root)
    output("Bootstrap prerequisites")
    output(f"  Git commit (git rev-parse --short HEAD): {commit}")
    output(f"  Python: {platform.python_version()} ({'OK' if python_ok else 'requires >= 3.11'})")
    output(f"  Node: {'OK' if node_ok else 'MISSING'} — {node_detail}")
    output(f"  npm: {'OK' if npm_ok else 'MISSING'} — {npm_detail}")
    output(f"  Docker: {'OK' if docker_ok else 'MISSING'} — {docker_detail}")
    return {
        "git_commit": commit,
        "python_ok": python_ok,
        "node_ok": node_ok,
        "npm_ok": npm_ok,
        "docker_ok": docker_ok,
    }


def _install_extras(root: Path, *, output: Any = print) -> bool:
    output(f'Installing project extras: python -m pip install -e "{PIP_EXTRAS}"')
    result = run_command(
        [sys.executable, "-m", "pip", "install", "-e", PIP_EXTRAS],
        cwd=root,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        output(f"ERROR: pip install failed ({result.returncode}): {detail[-2000:]}")
        return False
    return True


def _run_step(
    root: Path,
    label: str,
    command: Sequence[str],
    *,
    output: Any = print,
    cwd: Path | None = None,
) -> bool:
    output(f"{label}: {' '.join(command)}")
    result = run_command(command, cwd=cwd or root)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        output(f"ERROR: {label} failed ({result.returncode}): {detail[-2000:]}")
        return False
    return True


def _npm_command(root: Path, *args: str) -> list[str]:
    npm_path = shutil.which("npm")
    if npm_path is None:
        raise FileNotFoundError("npm was not found on PATH")
    return _command_for(npm_path, *args)


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--with-seed", action="store_true", help="seed private purchases, suppliers and company profile"
    )
    parser.add_argument(
        "--check-only", action="store_true", help="diagnose readiness without modifying anything"
    )
    parser.add_argument("--skip-frontend", action="store_true", help="skip npm install/build in frontend/")
    parser.add_argument(
        "--generate-dev-keys",
        action="store_true",
        help="fill blank local Ed25519 and email-token keys in .env",
    )
    args = parser.parse_args(argv)
    project_root = Path(root) if root is not None else _ROOT

    prereqs = _print_prerequisites(project_root)
    extras_status = detect_extras()
    print_extras(extras_status)
    if args.check_only:
        print_feature_matrix(build_feature_matrix(effective_env(project_root)))
        print(
            "Check-only mode: no files, packages, database migrations, seeds or frontend builds "
            "were modified."
        )
        return 0

    if not prereqs["python_ok"]:
        print("ERROR: Python 3.11 or newer is required.")
        return 1

    if not distribution_installed() or _missing_modules(extras_status):
        if not _install_extras(project_root):
            return 1
        extras_status = detect_extras()
        print_extras(extras_status)
    if _missing_modules(extras_status):
        print(
            "ERROR: required extras are still missing after installation: "
            + ", ".join(_missing_modules(extras_status))
        )
        return 1

    if ensure_env_file(project_root):
        print("Created .env from .env.example (review/complete optional secrets as needed).")
    if args.generate_dev_keys:
        updated = generate_dev_keys(project_root / ".env")
        if updated:
            print(f"Generated local dev keys in .env (values not printed): {', '.join(updated)}")
        else:
            print("Local dev keys already present in .env; nothing overwritten.")

    print_feature_matrix(build_feature_matrix(effective_env(project_root)))

    if not _run_step(
        project_root,
        "Applying database migrations",
        [sys.executable, "-m", "alembic", "upgrade", "head"],
    ):
        return 1

    if args.with_seed:
        if not _run_step(
            project_root,
            "Seeding private purchases",
            [
                sys.executable,
                "scripts/seed_private_purchases.py",
                "--file",
                "data/private_purchases_seed.csv",
            ],
        ):
            return 1
        if not _run_step(
            project_root,
            "Seeding supplier directory",
            [sys.executable, "scripts/seed_tissue_suppliers.py", "--file", "data/suppliers_seed.csv"],
        ):
            return 1
        try:
            profile = ensure_company_profile(project_root)
            print(f"Ensured default Company Profile ({profile}).")
        except Exception as exc:
            print(f"ERROR: company profile seed failed: {exc}")
            return 1

    if not args.skip_frontend:
        if not prereqs["npm_ok"]:
            print("ERROR: npm is required for frontend setup (or pass --skip-frontend).")
            return 1
        frontend = project_root / "frontend"
        if not frontend.is_dir():
            print(f"ERROR: frontend directory not found: {frontend}")
            return 1
        install_args = ("ci",) if (frontend / "package-lock.json").is_file() else ("install",)
        try:
            if not _run_step(
                project_root,
                "Installing frontend dependencies",
                _npm_command(project_root, *install_args),
                cwd=frontend,
            ):
                return 1
            if not _run_step(
                project_root,
                "Building frontend",
                _npm_command(project_root, "run", "build"),
                cwd=frontend,
            ):
                return 1
        except FileNotFoundError as exc:
            print(f"ERROR: {exc}")
            return 1

    print(
        f"Bootstrap complete for commit {prereqs['git_commit']}. "
        "Next: python -m src.preflight && python -m uvicorn src.main:app"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
