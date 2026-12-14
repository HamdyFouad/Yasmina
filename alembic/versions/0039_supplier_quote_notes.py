"""Add editable header notes to supplier quotes.

Revision ID: 0039_supplier_quote_notes
Revises: 0038_email_nullable_account
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0039_supplier_quote_notes"
down_revision = "0038_email_nullable_account"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "supplier_quotes",
        sa.Column("notes", sa.String(length=4000), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("supplier_quotes", "notes")
