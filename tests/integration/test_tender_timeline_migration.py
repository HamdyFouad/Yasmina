"""Live PostgreSQL upgrade/downgrade coverage for 0024 timeline/document groups."""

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


async def _shape(conn: asyncpg.Connection) -> tuple[set[str], int | None]:
    columns = {
        row["column_name"]
        for row in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name='tenders'"
        )
    }
    group_default = await conn.fetchval(
        "SELECT column_default FROM information_schema.columns "
        "WHERE table_name='tender_documents' AND column_name='document_group'"
    )
    return columns, group_default


async def test_timeline_and_doc_groups_migration_upgrades_and_downgrades() -> None:
    base_dsn = _plain_dsn()
    admin_dsn = _with_database(base_dsn, "postgres")
    database = f"yasmina_mig_0024_{uuid4().hex[:8]}"
    target_dsn = _with_database(base_dsn, database)
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database}"')
        await _run_alembic(target_dsn, "upgrade", "head")

        conn = await asyncpg.connect(target_dsn)
        try:
            columns, group_default = await _shape(conn)
            expected = {
                "documents_url",
                "published_at",
                "questions_deadline_at",
                "bid_opening_at",
                "contract_start_at",
                "contract_end_at",
            }
            assert expected <= columns
            assert group_default is not None and "further_documents" in group_default
            document_columns = {
                row["column_name"]
                for row in await conn.fetch(
                    "SELECT column_name FROM information_schema.columns WHERE table_name='tender_documents'"
                )
            }
            assert {"document_group", "relative_path"} <= document_columns
            assert await conn.fetchval(
                "SELECT 1 FROM pg_constraint WHERE conname='ck_tender_documents_document_group_valid'"
            )
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "downgrade", "0023_tender_qualification")
        conn = await asyncpg.connect(target_dsn)
        try:
            columns, _ = await _shape(conn)
            assert "documents_url" not in columns
            assert "published_at" not in columns
            document_columns = {
                row["column_name"]
                for row in await conn.fetch(
                    "SELECT column_name FROM information_schema.columns WHERE table_name='tender_documents'"
                )
            }
            assert "document_group" not in document_columns
        finally:
            await conn.close()

        await _run_alembic(target_dsn, "upgrade", "head")
        conn = await asyncpg.connect(target_dsn)
        try:
            columns, _ = await _shape(conn)
            assert "documents_url" in columns
        finally:
            await conn.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
