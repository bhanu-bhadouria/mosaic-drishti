"""add corporate_actions

Revision ID: 8c0433ecfa98
Revises: 2ffaf962d8a3
Create Date: 2026-12-02 18:21:45.905605

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8c0433ecfa98'
down_revision: Union[str, Sequence[str], None] = '2ffaf962d8a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "corporate_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("split_ratio", sa.Numeric(12, 6), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["stock_id"],
            ["stocks.id"],
            name=op.f("fk_corporate_actions_stock_id_stocks"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_corporate_actions")),
        sa.UniqueConstraint("stock_id", "date", name="uq_corporate_action_stock_date"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("corporate_actions")
