"""partner address

Revision ID: 3100c95735a5
Revises: c9fa07f1586c
Create Date: 2026-12-25 19:46:03.125845

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3100c95735a5'
down_revision: Union[str, Sequence[str], None] = 'c9fa07f1586c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Every partner needs an address. Existing partners get 'Not provided'."""
    # The temporary default fills the rows that already exist...
    op.add_column(
        "partners",
        sa.Column("address", sa.String(), nullable=False, server_default="Not provided"),
    )
    # ...then it is removed, so new partners must always give a real address.
    op.alter_column("partners", "address", server_default=None)


def downgrade() -> None:
    op.drop_column("partners", "address")
