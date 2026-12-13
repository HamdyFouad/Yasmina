"""phase 4: generic ERPNext outbox document types

Revision ID: 0036_phase4_erpnext_outbox
Revises: 0035_phase3_self_approval
Create Date: 2026-12-13 16:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0036_phase4_erpnext_outbox"
down_revision: str | None = "0035_phase3_self_approval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "quotation_sync_jobs",
        sa.Column(
            "doctype",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'Quotation'"),
        ),
    )
    op.add_column(
        "quotation_sync_jobs",
        sa.Column(
            "reference_type",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'customer_offer'"),
        ),
    )
    op.add_column(
        "quotation_sync_jobs",
        sa.Column("reference_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "quotation_sync_jobs",
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.execute("UPDATE quotation_sync_jobs SET reference_id = offer_id WHERE reference_id IS NULL")
    op.alter_column("quotation_sync_jobs", "offer_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    op.drop_constraint("uq_quotation_sync_jobs_offer_id", "quotation_sync_jobs", type_="unique")
    op.create_unique_constraint(
        "uq_quotation_sync_jobs_document",
        "quotation_sync_jobs",
        ["doctype", "reference_type", "reference_id"],
    )
    op.create_index(
        "ix_quotation_sync_jobs_reference_id",
        "quotation_sync_jobs",
        ["reference_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_quotation_sync_jobs_reference_id", table_name="quotation_sync_jobs")
    op.drop_constraint("uq_quotation_sync_jobs_document", "quotation_sync_jobs", type_="unique")
    op.create_unique_constraint(
        "uq_quotation_sync_jobs_offer_id",
        "quotation_sync_jobs",
        ["offer_id"],
    )
    op.alter_column(
        "quotation_sync_jobs",
        "offer_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.drop_column("quotation_sync_jobs", "payload")
    op.drop_column("quotation_sync_jobs", "reference_id")
    op.drop_column("quotation_sync_jobs", "reference_type")
    op.drop_column("quotation_sync_jobs", "doctype")
