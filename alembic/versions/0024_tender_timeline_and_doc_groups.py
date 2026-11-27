"""tender timeline and document groups

Revision ID: 0024_timeline_doc_groups
Revises: 0023_tender_qualification
Create Date: 2026-11-27 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0024_timeline_doc_groups"
down_revision: str | None = "0023_tender_qualification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tenders", sa.Column("documents_url", sa.String(length=1000), nullable=True))
    op.add_column(
        "tenders",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tenders",
        sa.Column("questions_deadline_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tenders",
        sa.Column("bid_opening_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tenders",
        sa.Column("contract_start_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tenders",
        sa.Column("contract_end_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.add_column(
        "tender_documents",
        sa.Column(
            "document_group",
            sa.String(length=64),
            server_default=sa.text("'further_documents'"),
            nullable=False,
        ),
    )
    op.add_column(
        "tender_documents",
        sa.Column("relative_path", sa.String(length=500), nullable=True),
    )
    op.create_check_constraint(
        "document_group_valid",
        "tender_documents",
        "document_group IN ('announcement', 'further_documents')",
    )
    op.create_index(
        "ix_tender_documents_document_group",
        "tender_documents",
        ["document_group"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_tender_documents_document_group", table_name="tender_documents")
    op.drop_constraint("document_group_valid", "tender_documents", type_="check")
    op.drop_column("tender_documents", "relative_path")
    op.drop_column("tender_documents", "document_group")

    op.drop_column("tenders", "contract_end_at")
    op.drop_column("tenders", "contract_start_at")
    op.drop_column("tenders", "bid_opening_at")
    op.drop_column("tenders", "questions_deadline_at")
    op.drop_column("tenders", "published_at")
    op.drop_column("tenders", "documents_url")
