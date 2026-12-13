"""phase 1: private lead -> tender link and email -> supplier quote link

Revision ID: 0034_phase1_intake
Revises: 0033_private_qualification
Create Date: 2026-12-12 22:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0034_phase1_intake"
down_revision: str | None = "0033_private_qualification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "private_opportunities",
        sa.Column("linked_tender_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_private_opportunities_linked_tender_id",
        "private_opportunities",
        "tenders",
        ["linked_tender_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_private_opportunities_linked_tender_id",
        "private_opportunities",
        ["linked_tender_id"],
    )

    op.add_column(
        "email_messages",
        sa.Column("supplier_quote_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_email_messages_supplier_quote_id",
        "email_messages",
        "supplier_quotes",
        ["supplier_quote_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_email_messages_supplier_quote_id",
        "email_messages",
        ["supplier_quote_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_email_messages_supplier_quote_id", table_name="email_messages")
    op.drop_constraint(
        "fk_email_messages_supplier_quote_id",
        "email_messages",
        type_="foreignkey",
    )
    op.drop_column("email_messages", "supplier_quote_id")

    op.drop_index("ix_private_opportunities_linked_tender_id", table_name="private_opportunities")
    op.drop_constraint(
        "fk_private_opportunities_linked_tender_id",
        "private_opportunities",
        type_="foreignkey",
    )
    op.drop_column("private_opportunities", "linked_tender_id")
