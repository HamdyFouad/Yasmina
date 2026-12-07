"""Live PostgreSQL upgrade/downgrade coverage for 0032 e-mail attachments."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import asyncpg
import pytest

from src.services.subprocess_utils import windows_no_window_kwargs

DATABASE_URL = os.getenv("YASMINA_TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="set YASMINA_TEST_DATABASE_URL to run PostgreSQL integration tests",
)


def _plain_dsn() -> str:
    assert DATABASE_URL is not None
    return DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://", 1)


def _with_database(dsn: str, database: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


async def _run_alembic(dsn: str, *args: str) -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        **windows_no_window_kwargs(),
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)


async def _column_state(dsn: str) -> tuple[bool, bool, str | None]:
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            "SELECT is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name='email_messages' AND column_name='attachments_json'"
        )
    finally:
        await conn.close()
    if row is None:
        return False, False, None
    return True, row["is_nullable"] == "NO", row["column_default"]


async def test_email_attachments_migration_upgrades_and_downgrades() -> None:
    base_dsn = _plain_dsn()
    admin_dsn = _with_database(base_dsn, "postgres")
    database = f"yasmina_mig_0032_{uuid4().hex[:8]}"
    target_dsn = _with_database(base_dsn, database)
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
        await _run_alembic(target_dsn, "upgrade", "head")

        exists, not_null, default = await _column_state(target_dsn)
        assert exists is True
        assert not_null is True
        assert default is not None and "[]" in default

        await _run_alembic(target_dsn, "downgrade", "0031_private_sector_sources")
        exists, _, _ = await _column_state(target_dsn)
        assert exists is False
        conn = await asyncpg.connect(target_dsn)
        try:
            assert await conn.fetchval("SELECT to_regclass('public.email_messages') IS NOT NULL")
            assert await conn.fetchval("SELECT to_regclass('public.private_sources') IS NOT NULL")
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "upgrade", "head")
        exists, _, _ = await _column_state(target_dsn)
        assert exists is True
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
