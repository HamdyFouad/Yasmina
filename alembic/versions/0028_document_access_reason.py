"""tender document access reason

Revision ID: 0028_document_access_reason
Revises: 0027_offer_supplier_link
Create Date: 2026-11-30 21:10:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0028_document_access_reason"
down_revision: str | None = "0027_offer_supplier_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tenders", sa.Column("document_access_reason", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("tenders", "document_access_reason")

