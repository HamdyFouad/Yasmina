"""Live PostgreSQL upgrade/downgrade coverage for 0030 private purchases."""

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


async def test_private_purchases_migration_upgrades_and_downgrades() -> None:
    base_dsn = _plain_dsn()
    admin_dsn = _with_database(base_dsn, "postgres")
    database = f"yasmina_mig_0030_{uuid4().hex[:8]}"
    target_dsn = _with_database(base_dsn, database)
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
        await _run_alembic(target_dsn, "upgrade", "head")

        conn = await asyncpg.connect(target_dsn)
        try:
            columns = {
                row["column_name"]
                for row in await conn.fetch(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='private_opportunities'"
                )
            }
            assert {
                "record_type",
                "source_domain",
                "source_url",
                "company_name",
                "company_type",
                "cpv_categories",
                "cpv_codes",
                "matched_keywords",
                "status",
                "linked_supplier_id",
                "linked_customer_id",
                "outreach_draft_json",
                "raw_metadata",
                "discovered_at",
                "qualification_score",
                "fit_verdict",
                "fit_reasons",
                "risk_flags",
                "qualification_summary",
                "qualification_json",
                "qualification_profile_version",
                "qualified_at",
            } <= columns
            indexes = {
                row["indexname"]
                for row in await conn.fetch(
                    "SELECT indexname FROM pg_indexes WHERE tablename='private_opportunities'"
                )
            }
            assert "uq_private_opportunities_source_url" in indexes
            assert "ix_private_opportunities_type_status" in indexes
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint WHERE conname='fk_private_opportunities_linked_supplier_id'"
            )
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint WHERE conname='fk_private_opportunities_linked_customer_id'"
            )
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint "
                "WHERE conname='ck_private_opportunities_private_volume_non_negative'"
            )
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint "
                "WHERE conname='ck_private_opportunities_private_qualification_score_range'"
            )
            assert await conn.fetchval("SELECT to_regclass('public.private_sources') IS NOT NULL")
            source_columns = {
                row["column_name"]
                for row in await conn.fetch(
                    "SELECT column_name FROM information_schema.columns WHERE table_name='private_sources'"
                )
            }
            assert {
                "name",
                "url",
                "source_domain",
                "record_type",
                "cpv_categories",
                "cpv_codes",
                "bundesland",
                "notes",
                "enabled",
                "status",
                "last_error",
                "last_fetched_at",
                "fetched_count",
                "inserted_count",
                "updated_count",
                "created_by",
            } <= source_columns
            assert await conn.fetchval("SELECT 1 FROM pg_constraint WHERE conname='uq_private_sources_url'")
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint WHERE conname='fk_private_opportunities_private_source_id'"
            )
            assert await conn.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='private_opportunities' AND column_name='private_source_id'"
            )
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "downgrade", "0029_awarded_contracts")
        conn = await asyncpg.connect(target_dsn)
        try:
            assert await conn.fetchval("SELECT to_regclass('public.private_opportunities') IS NULL") is True
            assert await conn.fetchval("SELECT to_regclass('public.private_sources') IS NULL") is True
            # Existing award data and supplier relationship column survive the downgrade.
            assert await conn.fetchval("SELECT to_regclass('public.awarded_contracts') IS NOT NULL")
            assert await conn.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name='suppliers' AND column_name='relationship_type'"
            )
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "upgrade", "head")
        conn = await asyncpg.connect(target_dsn)
        try:
            assert await conn.fetchval("SELECT to_regclass('public.private_opportunities') IS NOT NULL")
            assert await conn.fetchval("SELECT to_regclass('public.private_sources') IS NOT NULL")
        finally:
            await conn.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
