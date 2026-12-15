"""Cody training: reviewer columns on cody_messages and the cody_model_runs log

Revision ID: d5e7f9a1b246
Revises: c3d1e5f7a924
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = 'd5e7f9a1b246'
down_revision: Union[str, Sequence[str], None] = 'c3d1e5f7a924'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # main.py runs Base.metadata.create_all at startup, so new tables may already exist;
    # create_all never adds columns, though.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c['name'] for c in inspector.get_columns('cody_messages')}
    if 'reviewed_by' not in columns:
        op.add_column('cody_messages', sa.Column('reviewed_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True))
    if 'reviewed_at' not in columns:
        op.add_column('cody_messages', sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True))
    if 'cody_model_runs' not in inspector.get_table_names():
        op.create_table(
            'cody_model_runs',
            sa.Column('id', sa.Integer(), primary_key=True, index=True),
            sa.Column('trained_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('trigger', sa.String(), nullable=False),
            sa.Column('requested_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('saved', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('reason', sa.String(), nullable=True),
            sa.Column('examples', sa.Integer(), nullable=True),
            sa.Column('reviewed_examples', sa.Integer(), nullable=True),
            sa.Column('accuracy', sa.Float(), nullable=True),
            sa.Column('macro_f1', sa.Float(), nullable=True),
            sa.Column('metrics', JSONB(), nullable=True),
        )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('cody_model_runs')
    op.drop_column('cody_messages', 'reviewed_at')
    op.drop_column('cody_messages', 'reviewed_by')
