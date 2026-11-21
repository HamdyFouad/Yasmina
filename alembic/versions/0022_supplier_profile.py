"""supplier website and product categories

Revision ID: 0022_supplier_profile
Revises: 0021_dunning
Create Date: 2026-11-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0022_supplier_profile"
down_revision: str | None = "0021_dunning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("suppliers", sa.Column("website", sa.String(length=512), nullable=True))
    op.add_column(
        "suppliers",
        sa.Column(
            "product_categories",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("suppliers", "product_categories")
    op.drop_column("suppliers", "website")
