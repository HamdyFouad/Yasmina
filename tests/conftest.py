"""Shared pytest configuration for Project Yasmina."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TEST_DATABASE_TOKENS = ("test", "e2e", "mig", "tmp")


def _guard_live_database() -> None:
    """Refuse to point live-DB tests at the local development database.

    A previous full-suite run used ``YASMINA_TEST_DATABASE_URL=.../yasmina`` and
    left fixtures without invoice/offer lines in the local database, which made
    the list endpoints fail schema validation. Require an obviously dedicated
    database name so this cannot recur silently.
    """

    raw = os.getenv("YASMINA_TEST_DATABASE_URL")
    if not raw:
        return
    try:
        database = make_url(raw).database or ""
    except Exception:
        return
    if any(token in database.casefold() for token in _TEST_DATABASE_TOKENS):
        return
    raise pytest.UsageError(
        f"YASMINA_TEST_DATABASE_URL points at database {database!r}. "
        "Live PostgreSQL tests only run against a dedicated test database "
        "(the name must contain 'test', 'e2e', 'mig' or 'tmp')."
    )


def pytest_configure(config: pytest.Config) -> None:
    _guard_live_database()


@pytest.fixture()
def workspace_tmp() -> Iterator[Path]:
    """Writable temp directory inside the repo (sandbox-safe, git-ignored)."""

    path = ROOT / "var" / "pytest-tmp" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
