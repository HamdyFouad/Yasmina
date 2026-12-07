"""Filter compilation tests for JSONB search columns.

Both Private Purchases and Market Winners store CPV codes in ``jsonb`` columns.
SQLAlchemy's ORM comparator has no ``.astext`` on ``JSONB``, so a keyword search
must cast the column to text; these tests compile the statements offline so the
regression is caught without PostgreSQL.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.dialects import postgresql

from src.models.orm import AwardedContract, PrivateOpportunity
from src.repositories.award_repository import (
    AwardFilter,
)
from src.repositories.award_repository import (
    _conditions as award_conditions,
)
from src.repositories.private_purchase_repository import (
    PrivateOpportunityFilter,
)
from src.repositories.private_purchase_repository import (
    _conditions as private_conditions,
)


def compile_sql(statement: Select[Any]) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


def test_private_search_filter_casts_jsonb_columns_to_text() -> None:
    statement = select(PrivateOpportunity).where(
        *private_conditions(PrivateOpportunityFilter(search="Müllsäcke"))
    )

    sql = compile_sql(statement)
    assert "CAST(private_opportunities.cpv_codes AS TEXT) ILIKE" in sql
    assert "CAST(private_opportunities.matched_keywords AS TEXT) ILIKE" in sql


def test_private_search_filter_covers_company_city_and_title() -> None:
    sql = compile_sql(
        select(PrivateOpportunity).where(*private_conditions(PrivateOpportunityFilter(search="Hygiene")))
    )

    for column in ("company_name", "title", "description", "city", "bundesland"):
        assert f"private_opportunities.{column} ILIKE" in sql


def test_private_cpv_filter_compares_the_eight_digit_base() -> None:
    sql = compile_sql(
        select(PrivateOpportunity).where(
            *private_conditions(PrivateOpportunityFilter(cpv_prefixes=("19640000",)))
        )
    )

    assert "jsonb_array_elements_text" in sql
    assert "left(" in sql.lower()
    assert "regexp_replace" in sql


def test_award_search_filter_casts_jsonb_cpv_codes() -> None:
    sql = compile_sql(select(AwardedContract).where(*award_conditions(AwardFilter(search="Müllsäcke"))))

    assert "CAST(awarded_contracts.cpv_codes AS TEXT) ILIKE" in sql
