"""supplier website, product-category slugs and location index

Revision ID: 0022_supplier_categories
Revises: 0021_dunning
Create Date: 2026-11-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0022_supplier_categories"
down_revision: str | None = "0021_dunning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("suppliers", sa.Column("website", sa.String(length=500), nullable=True))
    op.add_column(
        "suppliers",
        sa.Column(
            "product_categories",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_suppliers_product_categories",
        "suppliers",
        ["product_categories"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_suppliers_country_code",
        "suppliers",
        ["country_code"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_suppliers_country_code", table_name="suppliers")
    op.drop_index("ix_suppliers_product_categories", table_name="suppliers")
    op.drop_column("suppliers", "product_categories")
    op.drop_column("suppliers", "website")
