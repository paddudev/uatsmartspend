"""Add markets module tables and capabilities

Revision ID: a3c5e7f9b201
Revises: e2c7d4f81a95
Create Date: 2026-12-09 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = 'a3c5e7f9b201'
down_revision: Union[str, Sequence[str], None] = 'e2c7d4f81a95'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'market_instruments',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('symbol', sa.String(), nullable=False, unique=True, index=True),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('exchange', sa.String(), nullable=False),
        sa.Column('yahoo_ticker', sa.String(), nullable=False),
        sa.Column('asset_type', sa.String(), nullable=False),
        sa.Column('sector', sa.String(), nullable=True),
        sa.Column('is_fno', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('is_active', sa.Integer(), nullable=False, server_default='1'),
    )
    op.create_table(
        'market_signals',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('instrument_fk', sa.Integer(), sa.ForeignKey('market_instruments.id'), nullable=False, index=True),
        sa.Column('timeframe', sa.String(), nullable=False, index=True),
        sa.Column('action', sa.String(), nullable=False),
        sa.Column('confidence', sa.Float(), nullable=False),
        sa.Column('technical_score', sa.Float(), nullable=True),
        sa.Column('fundamental_score', sa.Float(), nullable=True),
        sa.Column('entry', sa.Float(), nullable=False),
        sa.Column('stop_loss', sa.Float(), nullable=False),
        sa.Column('target', sa.Float(), nullable=False),
        sa.Column('risk_reward', sa.Float(), nullable=False),
        sa.Column('via_futures', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('reasons', JSONB(), nullable=True),
        sa.Column('technicals', JSONB(), nullable=True),
        sa.Column('fundamentals', JSONB(), nullable=True),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('valid_until', sa.DateTime(timezone=True), nullable=False),
        sa.Column('is_stale', sa.Integer(), nullable=False, server_default='0'),
    )
    op.create_table(
        'market_fundamentals',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('instrument_fk', sa.Integer(), sa.ForeignKey('market_instruments.id'), nullable=False, unique=True),
        sa.Column('score', sa.Float(), nullable=True),
        sa.Column('sentiment', sa.Float(), nullable=True),
        sa.Column('metrics', JSONB(), nullable=True),
        sa.Column('news', JSONB(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        'market_model_runs',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('timeframe', sa.String(), nullable=False),
        sa.Column('trained_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('metrics', JSONB(), nullable=True),
        sa.Column('model_path', sa.String(), nullable=True),
    )
    op.create_table(
        'market_jobs',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('job', sa.String(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('requested_by', sa.Integer(), nullable=True),
        sa.Column('detail', JSONB(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    )

    capabilitymaster = sa.table(
        'capabilitymaster',
        sa.column('name', sa.String),
        sa.column('description', sa.String),
        sa.column('tag', sa.String),
    )
    op.bulk_insert(
        capabilitymaster,
        [
            {'name': 'get_market_signals', 'description': 'View market trade signals', 'tag': 'markets'},
            {'name': 'manage_market_signals', 'description': 'Trigger market scans and model retraining', 'tag': 'markets'},
        ],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM capabilitymaster WHERE name IN ('get_market_signals', 'manage_market_signals')")
    op.drop_table('market_jobs')
    op.drop_table('market_model_runs')
    op.drop_table('market_fundamentals')
    op.drop_table('market_signals')
    op.drop_table('market_instruments')
