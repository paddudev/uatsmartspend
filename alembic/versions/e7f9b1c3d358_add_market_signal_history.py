"""Market signal history: every card kept and later scored, for Cody's "best past signals"

Revision ID: e7f9b1c3d358
Revises: d5e7f9a1b246
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e7f9b1c3d358'
down_revision: Union[str, Sequence[str], None] = 'd5e7f9a1b246'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    # main.py runs Base.metadata.create_all at startup, so the table may already exist.
    if 'market_signal_history' not in sa.inspect(bind).get_table_names():
        op.create_table(
            'market_signal_history',
            sa.Column('id', sa.Integer(), primary_key=True, index=True),
            sa.Column('instrument_fk', sa.Integer(), sa.ForeignKey('market_instruments.id'), nullable=False, index=True),
            sa.Column('timeframe', sa.String(), nullable=False, index=True),
            sa.Column('action', sa.String(), nullable=False),
            sa.Column('tier', sa.String(), nullable=False),
            sa.Column('confidence', sa.Float(), nullable=False),
            sa.Column('entry', sa.Float(), nullable=False),
            sa.Column('stop_loss', sa.Float(), nullable=False),
            sa.Column('target', sa.Float(), nullable=False),
            sa.Column('risk_reward', sa.Float(), nullable=False),
            sa.Column('expected_r', sa.Float(), nullable=True),
            sa.Column('backtest_win_rate', sa.Float(), nullable=True),
            sa.Column('hold_bars', sa.Integer(), nullable=False),
            sa.Column('bar_time', sa.String(), nullable=False),
            sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False, index=True),
            sa.Column('outcome', sa.String(), nullable=True),
            sa.Column('r_multiple', sa.Float(), nullable=True),
            sa.Column('return_pct', sa.Float(), nullable=True),
            sa.Column('evaluated_at', sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint('instrument_fk', 'timeframe', 'action', 'bar_time', name='uq_signal_history_setup'),
        )
    # Start the history with the cards on screen now.
    op.execute("""
        INSERT INTO market_signal_history (instrument_fk, timeframe, action, tier, confidence, entry, stop_loss, target,
            risk_reward, expected_r, backtest_win_rate, hold_bars, bar_time, generated_at)
        SELECT instrument_fk, timeframe, action, tier, confidence, entry, stop_loss, target, risk_reward,
               (technicals->>'expected_r')::float, (technicals->>'backtest_win_rate')::float,
               COALESCE((technicals->>'hold_bars')::int, CASE timeframe WHEN 'hourly' THEN 12 WHEN 'daily' THEN 10 ELSE 8 END),
               technicals->>'bar_time', generated_at
        FROM market_signals
        WHERE technicals->>'bar_time' IS NOT NULL
        ON CONFLICT ON CONSTRAINT uq_signal_history_setup DO NOTHING
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('market_signal_history')
