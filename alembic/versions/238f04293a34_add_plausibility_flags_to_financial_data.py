"""add plausibility_flags to financial_data

Revision ID: 238f04293a34
Revises: 80148c97a1d2
Create Date: 2026-12-17 11:28:44.581262

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '238f04293a34'
down_revision: Union[str, Sequence[str], None] = '80148c97a1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('financial_data', sa.Column('plausibility_flags', postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('financial_data', 'plausibility_flags')
