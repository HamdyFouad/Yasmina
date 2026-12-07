"""private sector custom source URLs

Revision ID: 0031_private_sector_sources
Revises: 0030_private_purchases
Create Date: 2026-12-08 09:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0031_private_sector_sources"
down_revision: str | None = "0030_private_purchases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS_VALUES = (
    "'new', 'ok', 'partial', 'robots_denied', 'blocked', 'unreachable', 'error'"
)


def upgrade() -> None:
    op.create_table(
        "private_sources",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=False),
        sa.Column("source_domain", sa.String(length=255), nullable=False),
        sa.Column(
            "record_type",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'corporate_buyer_portal'"),
        ),
        sa.Column(
            "cpv_categories",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "cpv_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("bundesland", sa.String(length=64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'new'"),
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("inserted_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("url", name="uq_private_sources_url"),
        sa.CheckConstraint(
            f"status IN ({_STATUS_VALUES})",
            name="private_source_status_valid",
        ),
        sa.CheckConstraint(
            "fetched_count >= 0 AND inserted_count >= 0 AND updated_count >= 0",
            name="private_source_counts_non_negative",
        ),
    )
    op.create_index("ix_private_sources_source_domain", "private_sources", ["source_domain"])
    op.create_index("ix_private_sources_record_type", "private_sources", ["record_type"])
    op.create_index("ix_private_sources_enabled", "private_sources", ["enabled"])
    op.create_index(
        "ix_private_sources_enabled_status",
        "private_sources",
        ["enabled", "status"],
    )

    op.add_column(
        "private_opportunities",
        sa.Column("private_source_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_private_opportunities_private_source_id",
        "private_opportunities",
        "private_sources",
        ["private_source_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_private_opportunities_private_source_id",
        "private_opportunities",
        ["private_source_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_private_opportunities_private_source_id",
        table_name="private_opportunities",
    )
    op.drop_constraint(
        "fk_private_opportunities_private_source_id",
        "private_opportunities",
        type_="foreignkey",
    )
    op.drop_column("private_opportunities", "private_source_id")

    op.drop_index("ix_private_sources_enabled_status", table_name="private_sources")
    op.drop_index("ix_private_sources_enabled", table_name="private_sources")
    op.drop_index("ix_private_sources_record_type", table_name="private_sources")
    op.drop_index("ix_private_sources_source_domain", table_name="private_sources")
    op.drop_table("private_sources")
