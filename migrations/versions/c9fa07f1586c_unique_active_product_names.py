"""unique active product names

Revision ID: c9fa07f1586c
Revises: dc77abe1b645
Create Date: 2026-12-25 16:42:53.983248

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9fa07f1586c'
down_revision: Union[str, Sequence[str], None] = 'dc77abe1b645'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Two active products can't share a name (ignoring case)."""
    op.create_index(
        "uq_products_active_name",
        "products",
        [sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("NOT is_archived"),
    )


def downgrade() -> None:
    op.drop_index("uq_products_active_name", table_name="products")
