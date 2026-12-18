"""Live PostgreSQL coverage for Phase 8B catalogue matching fixes."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import (
    GloveSize,
    MaterialType,
    StandardizedColor,
    UnitOfMeasure,
)
from src.models.orm import CatalogArticle, Supplier
from src.models.schemas import TenderItem
from src.services.matching_service import (
    HybridMatchingService,
    PgVectorCatalogRepository,
)

DATABASE_URL = os.getenv("YASMINA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="set YASMINA_TEST_DATABASE_URL to run PostgreSQL integration tests",
)


def settings() -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        app_env="test",
        jwt_secret_key="phase8b-matching-jwt-secret-32-bytes",
        api_admin_password="test-admin-password",
    )


def _vector(index: int) -> list[float]:
    vector = [0.0] * 1024
    vector[index] = 1.0
    return vector


async def test_pgvector_candidates_include_null_embedding_nulls_last_and_model_guard() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    supplier_id = uuid4()
    article_ids = [uuid4(), uuid4(), uuid4()]
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"MATCH-DB-{suffix}",
                email="match-supplier@example.de",
                country_code="DE",
            )
            session.add(supplier)
            await session.flush()
            session.add_all(
                [
                    CatalogArticle(
                        id=article_ids[0],
                        supplier_id=supplier_id,
                        article_number=f"NULL-{suffix}",
                        description="Nitrilhandschuhe blau Größe M",
                        material=MaterialType.NITRILE,
                        color=StandardizedColor.BLUE,
                        glove_size=GloveSize.M,
                        unit=UnitOfMeasure.KARTON,
                        embedding=None,
                        embedding_model=None,
                    ),
                    CatalogArticle(
                        id=article_ids[1],
                        supplier_id=supplier_id,
                        article_number=f"OTHER-{suffix}",
                        description="Nitrilhandschuhe blau Größe M",
                        material=MaterialType.NITRILE,
                        color=StandardizedColor.BLUE,
                        glove_size=GloveSize.M,
                        unit=UnitOfMeasure.KARTON,
                        embedding=_vector(0),
                        embedding_model="other-model",
                    ),
                    CatalogArticle(
                        id=article_ids[2],
                        supplier_id=supplier_id,
                        article_number=f"ACTIVE-{suffix}",
                        description="Nitrilhandschuhe blau Größe M",
                        material=MaterialType.NITRILE,
                        color=StandardizedColor.BLUE,
                        glove_size=GloveSize.M,
                        unit=UnitOfMeasure.KARTON,
                        embedding=_vector(1),
                        embedding_model="BAAI/bge-m3",
                    ),
                ]
            )
            await session.commit()

            item = TenderItem(
                position_number="1.1",
                short_text="Nitrilhandschuhe blau Größe M",
                quantity=Decimal("10"),
                unit=UnitOfMeasure.KARTON,
                material=MaterialType.NITRILE,
                color=StandardizedColor.BLUE,
                glove_size=GloveSize.M,
            )
            candidates = await PgVectorCatalogRepository(session).candidates(
                item,
                query_embedding=_vector(0),
                limit=10,
            )
            numbers = [candidate.article_number for candidate in candidates]
            assert f"NULL-{suffix}" in numbers
            assert numbers[-1] == f"NULL-{suffix}"

            results = await HybridMatchingService(
                embedding_model="BAAI/bge-m3",
                min_score=0.0,
            ).match_database(
                session,
                item,
                query_embedding=_vector(0),
                limit=10,
                embedding_model="BAAI/bge-m3",
            )
            by_number = {result.candidate.article_number: result for result in results}
            assert by_number[f"ACTIVE-{suffix}"].semantic_score == pytest.approx(0.0)
            assert by_number[f"OTHER-{suffix}"].semantic_score is None
            assert "semantic" not in by_number[f"OTHER-{suffix}"].reasons
            assert by_number[f"NULL-{suffix}"].semantic_score is None
            assert "semantic" not in by_number[f"NULL-{suffix}"].reasons

        async with factory() as session:
            await session.execute(delete(CatalogArticle).where(CatalogArticle.id.in_(article_ids)))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        await dispose_engine()
