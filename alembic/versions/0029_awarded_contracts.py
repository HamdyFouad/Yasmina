"""awarded contracts and supplier relationship type

Revision ID: 0029_awarded_contracts
Revises: 0028_document_access_reason
Create Date: 2026-12-01 21:30:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0029_awarded_contracts"
down_revision: str | None = "0028_document_access_reason"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "awarded_contracts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("source_portal", sa.String(length=32), nullable=False, server_default="ted"),
        sa.Column("source_notice_id", sa.String(length=256), nullable=False),
        sa.Column("tender_reference", sa.String(length=256), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("winner_name", sa.String(length=256), nullable=False),
        sa.Column("winner_normalized_key", sa.String(length=256), nullable=False),
        sa.Column("winner_street", sa.String(length=256), nullable=True),
        sa.Column("winner_postal_code", sa.String(length=16), nullable=True),
        sa.Column("winner_city", sa.String(length=128), nullable=True),
        sa.Column("winner_bundesland", sa.String(length=64), nullable=True),
        sa.Column("winner_country", sa.String(length=2), nullable=False, server_default="DE"),
        sa.Column("winner_website", sa.String(length=500), nullable=True),
        sa.Column("winner_email", sa.String(length=320), nullable=True),
        sa.Column("winner_phone", sa.String(length=64), nullable=True),
        sa.Column("contracting_authority", sa.String(length=256), nullable=True),
        sa.Column("authority_city", sa.String(length=128), nullable=True),
        sa.Column("authority_bundesland", sa.String(length=64), nullable=True),
        sa.Column(
            "cpv_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("category_label", sa.String(length=128), nullable=True),
        sa.Column("award_date", sa.Date(), nullable=True),
        sa.Column("award_year", sa.Integer(), nullable=True),
        sa.Column("awarded_value_net", sa.Numeric(18, 2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="EUR"),
        sa.Column("notice_url", sa.String(length=1000), nullable=True),
        sa.Column(
            "raw_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("linked_supplier_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "outreach_draft_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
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
            name="fk_awarded_contracts_linked_supplier_id",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "source_portal",
            "source_notice_id",
            name="uq_awarded_contracts_portal_notice",
        ),
        sa.CheckConstraint(
            "award_year IS NULL OR award_year BETWEEN 2000 AND 2100",
            name="awarded_contract_year_range",
        ),
        sa.CheckConstraint(
            "awarded_value_net IS NULL OR awarded_value_net >= 0",
            name="awarded_contract_value_non_negative",
        ),
    )
    op.create_index("ix_awarded_contracts_winner_name", "awarded_contracts", ["winner_name"])
    op.create_index(
        "ix_awarded_contracts_winner_normalized_key",
        "awarded_contracts",
        ["winner_normalized_key"],
    )
    op.create_index("ix_awarded_contracts_award_date", "awarded_contracts", ["award_date"])
    op.create_index("ix_awarded_contracts_award_year", "awarded_contracts", ["award_year"])
    op.create_index(
        "ix_awarded_contracts_winner_bundesland",
        "awarded_contracts",
        ["winner_bundesland"],
    )
    op.create_index(
        "ix_awarded_contracts_linked_supplier_id",
        "awarded_contracts",
        ["linked_supplier_id"],
    )
    op.create_index(
        "ix_awarded_contracts_winner_year",
        "awarded_contracts",
        ["winner_normalized_key", "award_year"],
    )
    op.create_index(
        "ix_awarded_contracts_bundesland_year",
        "awarded_contracts",
        ["winner_bundesland", "award_year"],
    )
    op.add_column("suppliers", sa.Column("relationship_type", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("suppliers", "relationship_type")
    op.drop_index("ix_awarded_contracts_bundesland_year", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_winner_year", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_linked_supplier_id", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_winner_bundesland", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_award_year", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_award_date", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_winner_normalized_key", table_name="awarded_contracts")
    op.drop_index("ix_awarded_contracts_winner_name", table_name="awarded_contracts")
    op.drop_table("awarded_contracts")
