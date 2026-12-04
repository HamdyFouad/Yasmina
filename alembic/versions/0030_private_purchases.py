"""private-sector purchases discovery

Revision ID: 0030_private_purchases
Revises: 0029_awarded_contracts
Create Date: 2026-12-05 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0030_private_purchases"
down_revision: str | None = "0029_awarded_contracts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "private_opportunities",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("record_type", sa.String(length=32), nullable=False),
        sa.Column("source_domain", sa.String(length=255), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=False, unique=True),
        sa.Column("source_label", sa.String(length=256), nullable=True),
        sa.Column("company_name", sa.String(length=256), nullable=False),
        sa.Column(
            "company_type",
            sa.String(length=32),
            nullable=False,
            server_default="other",
        ),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("street", sa.String(length=256), nullable=True),
        sa.Column("postal_code", sa.String(length=16), nullable=True),
        sa.Column("city", sa.String(length=128), nullable=True),
        sa.Column("bundesland", sa.String(length=64), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=False, server_default="DE"),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("contact_phone", sa.String(length=64), nullable=True),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("portal_registration_url", sa.String(length=1000), nullable=True),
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
        sa.Column(
            "matched_keywords",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("deadline_date", sa.Date(), nullable=True),
        sa.Column("estimated_volume_net", sa.Numeric(18, 2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="new",
        ),
        sa.Column("linked_supplier_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("linked_customer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "outreach_draft_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "raw_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "discovered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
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
        sa.ForeignKeyConstraint(
            ["linked_supplier_id"],
            ["suppliers.id"],
            name="fk_private_opportunities_linked_supplier_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["linked_customer_id"],
            ["customers.id"],
            name="fk_private_opportunities_linked_customer_id",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "source_url",
            name="uq_private_opportunities_source_url",
        ),
        sa.CheckConstraint(
            "estimated_volume_net IS NULL OR estimated_volume_net >= 0",
            name="private_volume_non_negative",
        ),
    )
    op.create_index(
        "ix_private_opportunities_record_type",
        "private_opportunities",
        ["record_type"],
    )
    op.create_index(
        "ix_private_opportunities_source_domain",
        "private_opportunities",
        ["source_domain"],
    )
    op.create_index(
        "ix_private_opportunities_company_name",
        "private_opportunities",
        ["company_name"],
    )
    op.create_index(
        "ix_private_opportunities_bundesland",
        "private_opportunities",
        ["bundesland"],
    )
    op.create_index(
        "ix_private_opportunities_deadline_date",
        "private_opportunities",
        ["deadline_date"],
    )
    op.create_index(
        "ix_private_opportunities_status",
        "private_opportunities",
        ["status"],
    )
    op.create_index(
        "ix_private_opportunities_linked_supplier_id",
        "private_opportunities",
        ["linked_supplier_id"],
    )
    op.create_index(
        "ix_private_opportunities_linked_customer_id",
        "private_opportunities",
        ["linked_customer_id"],
    )
    op.create_index(
        "ix_private_opportunities_type_status",
        "private_opportunities",
        ["record_type", "status"],
    )
    op.create_index(
        "ix_private_opportunities_bundesland_type",
        "private_opportunities",
        ["bundesland", "record_type"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_private_opportunities_bundesland_type",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_type_status",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_linked_customer_id",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_linked_supplier_id",
        table_name="private_opportunities",
    )
    op.drop_index("ix_private_opportunities_status", table_name="private_opportunities")
    op.drop_index(
        "ix_private_opportunities_deadline_date",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_bundesland",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_company_name",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_source_domain",
        table_name="private_opportunities",
    )
    op.drop_index(
        "ix_private_opportunities_record_type",
        table_name="private_opportunities",
    )
    op.drop_table("private_opportunities")
