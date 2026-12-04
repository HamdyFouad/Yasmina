"""Live PostgreSQL upgrade/downgrade coverage for 0025 email OAuth tables."""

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


async def _tables(conn: asyncpg.Connection) -> set[str]:
    rows = await conn.fetch("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
    return {row["table_name"] for row in rows}


async def test_email_oauth_migration_upgrades_and_downgrades() -> None:
    base_dsn = _plain_dsn()
    admin_dsn = _with_database(base_dsn, "postgres")
    database = f"yasmina_mig_0025_{uuid4().hex[:8]}"
    target_dsn = _with_database(base_dsn, database)
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
        await _run_alembic(target_dsn, "upgrade", "head")
        conn = await asyncpg.connect(target_dsn)
        try:
            tables = await _tables(conn)
            assert "connected_email_accounts" in tables
            assert "email_messages" in tables
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint WHERE conname='uq_email_messages_account_provider_message'"
            )
            assert await conn.fetchval(
                "SELECT 1 FROM pg_indexes WHERE indexname='ix_connected_email_accounts_email_address'"
            )
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "downgrade", "0024_timeline_doc_groups")
        conn = await asyncpg.connect(target_dsn)
        try:
            tables = await _tables(conn)
            assert "connected_email_accounts" not in tables
            assert "email_messages" not in tables
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "upgrade", "head")
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
