"""Live PostgreSQL upgrade/downgrade coverage for 0023_tender_qualification."""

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


async def _p10_shape(conn: asyncpg.Connection) -> tuple[bool, str | None, int]:
    tables = {
        row["tablename"]
        for row in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public'")
    }
    access = await conn.fetchval(
        "SELECT character_maximum_length FROM information_schema.columns "
        "WHERE table_name='tenders' AND column_name='document_access_status'"
    )
    profile = await conn.fetchrow(
        "SELECT company_stage, reference_count, target_regions, core_product_categories FROM company_profiles"
    )
    return (
        {"company_profiles", "tender_documents", "tender_qualifications"} <= tables,
        access,
        int(profile["reference_count"]) if profile else -1,
    )


async def test_tender_qualification_migration_upgrades_and_downgrades() -> None:
    base_dsn = _plain_dsn()
    admin_dsn = _with_database(base_dsn, "postgres")
    database = f"yasmina_mig_0023_{uuid4().hex[:8]}"
    target_dsn = _with_database(base_dsn, database)
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
        await _run_alembic(target_dsn, "upgrade", "head")

        conn = await asyncpg.connect(target_dsn)
        try:
            tables, access, references = await _p10_shape(conn)
            assert tables
            assert access == 32
            assert references == 0
            stage = await conn.fetchval("SELECT company_stage FROM company_profiles")
            categories = await conn.fetchval("SELECT core_product_categories FROM company_profiles")
            assert stage == "startup"
            assert "toilet_paper" in categories
            indexes = {
                row["indexname"]
                for row in await conn.fetch(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE tablename IN ('tender_documents','tender_qualifications','tenders')"
                )
            }
            assert "ix_tender_documents_tender_created" in indexes
            assert "ix_tender_qualifications_fit_score" in indexes
            assert "ix_tenders_document_access_status" in indexes
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "downgrade", "0022_supplier_categories")
        conn = await asyncpg.connect(target_dsn)
        try:
            tables = {
                row["tablename"]
                for row in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            }
            column = await conn.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='tenders' AND column_name='document_access_status'"
            )
            assert "company_profiles" not in tables
            assert "tender_documents" not in tables
            assert "tender_qualifications" not in tables
            assert column is None
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "upgrade", "head")
        conn = await asyncpg.connect(target_dsn)
        try:
            tables, access, references = await _p10_shape(conn)
            assert tables
            assert access == 32
            assert references == 0
        finally:
            await conn.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
