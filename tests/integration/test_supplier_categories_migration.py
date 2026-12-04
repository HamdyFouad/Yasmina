"""Live PostgreSQL upgrade/downgrade coverage for 0022_supplier_categories."""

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


async def _has_supplier_profile(conn: asyncpg.Connection) -> bool:
    column = await conn.fetchval(
        "SELECT udt_name FROM information_schema.columns "
        "WHERE table_name='suppliers' AND column_name='product_categories'"
    )
    website = await conn.fetchval(
        "SELECT character_maximum_length FROM information_schema.columns "
        "WHERE table_name='suppliers' AND column_name='website'"
    )
    indexes = {
        row["indexname"]
        for row in await conn.fetch("SELECT indexname FROM pg_indexes WHERE tablename='suppliers'")
    }
    return (
        column == "_text"
        and website == 500
        and "ix_suppliers_product_categories" in indexes
        and "ix_suppliers_country_code" in indexes
    )


async def test_supplier_categories_migration_upgrades_and_downgrades() -> None:
    base_dsn = _plain_dsn()
    admin_dsn = _with_database(base_dsn, "postgres")
    database = f"yasmina_mig_0022_{uuid4().hex[:8]}"
    target_dsn = _with_database(base_dsn, database)
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
        await _run_alembic(target_dsn, "upgrade", "head")

        conn = await asyncpg.connect(target_dsn)
        try:
            assert await _has_supplier_profile(conn)
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "downgrade", "0021_dunning")
        conn = await asyncpg.connect(target_dsn)
        try:
            column = await conn.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='suppliers' AND column_name='product_categories'"
            )
            index = await conn.fetchval(
                "SELECT 1 FROM pg_indexes WHERE indexname='ix_suppliers_product_categories'"
            )
            assert column is None
            assert index is None
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "upgrade", "head")
        conn = await asyncpg.connect(target_dsn)
        try:
            assert await _has_supplier_profile(conn)
        finally:
            await conn.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
