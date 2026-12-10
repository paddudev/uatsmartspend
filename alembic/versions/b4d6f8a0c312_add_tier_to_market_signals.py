"""Add tier (strong / watchlist) to market_signals

Revision ID: b4d6f8a0c312
Revises: a3c5e7f9b201
Create Date: 2026-12-09 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4d6f8a0c312'
down_revision: Union[str, Sequence[str], None] = 'a3c5e7f9b201'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('market_signals', sa.Column('tier', sa.String(), nullable=False, server_default='strong'))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('market_signals', 'tier')
