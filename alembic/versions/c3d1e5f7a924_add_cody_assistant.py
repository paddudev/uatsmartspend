"""Add Cody assistant: capabilities and conversation tables

Revision ID: c3d1e5f7a924
Revises: b4d6f8a0c312
Create Date: 2026-12-14 00:00:00.000000

"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = 'c3d1e5f7a924'
down_revision: Union[str, Sequence[str], None] = 'b4d6f8a0c312'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _grant(bind, capability: str, only_groups_with: str | None = None) -> None:
    """Adds a capability id to user groups (all groups, or those holding another capability)."""
    cap_id = bind.execute(sa.text("SELECT id FROM capabilitymaster WHERE name = :n"), {"n": capability}).scalar()
    required = None
    if only_groups_with:
        required = bind.execute(sa.text("SELECT id FROM capabilitymaster WHERE name = :n"), {"n": only_groups_with}).scalar()
        if required is None:
            return
    for gid, caps in bind.execute(sa.text("SELECT id, capabilitymaster_fk FROM usergroup")).all():
        ids = list((caps or {}).get("capability_ids", []))
        if required is not None and required not in ids:
            continue
        if cap_id not in ids:
            ids.append(cap_id)
            bind.execute(sa.text("UPDATE usergroup SET capabilitymaster_fk = CAST(:c AS JSONB) WHERE id = :g"),
                         {"c": json.dumps({**(caps or {}), "capability_ids": ids}), "g": gid})


def _revoke(bind, names: tuple[str, ...]) -> None:
    gone = {r[0] for r in bind.execute(sa.text("SELECT id FROM capabilitymaster WHERE name = ANY(:n)"), {"n": list(names)}).all()}
    for gid, caps in bind.execute(sa.text("SELECT id, capabilitymaster_fk FROM usergroup")).all():
        ids = list((caps or {}).get("capability_ids", []))
        if gone & set(ids):
            bind.execute(sa.text("UPDATE usergroup SET capabilitymaster_fk = CAST(:c AS JSONB) WHERE id = :g"),
                         {"c": json.dumps({**caps, "capability_ids": [i for i in ids if i not in gone]}), "g": gid})


def upgrade() -> None:
    """Upgrade schema."""
    # main.py runs Base.metadata.create_all at startup, so the tables may already exist.
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if 'cody_conversations' not in existing:
        _create_conversations()
    if 'cody_messages' not in existing:
        _create_messages()
    _seed_capabilities()


def _create_conversations() -> None:
    op.create_table(
        'cody_conversations',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('user_fk', sa.Integer(), sa.ForeignKey('users.id'), nullable=False, index=True),
        sa.Column('is_active', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def _create_messages() -> None:
    op.create_table(
        'cody_messages',
        sa.Column('id', sa.Integer(), primary_key=True, index=True),
        sa.Column('conversation_fk', sa.Integer(), sa.ForeignKey('cody_conversations.id'), nullable=False, index=True),
        sa.Column('user_fk', sa.Integer(), sa.ForeignKey('users.id'), nullable=False, index=True),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('intent', sa.String(), nullable=True),
        sa.Column('confidence', sa.Float(), nullable=True),
        sa.Column('details', JSONB(), nullable=True),
        sa.Column('answer', JSONB(), nullable=False),
        sa.Column('feedback', sa.Integer(), nullable=True),
        sa.Column('reviewed_intent', sa.String(), nullable=True),
        sa.Column('review_status', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def _seed_capabilities() -> None:
    capabilitymaster = sa.table('capabilitymaster', sa.column('name', sa.String),
                                sa.column('description', sa.String), sa.column('tag', sa.String))
    op.bulk_insert(capabilitymaster, [
        {'name': 'use_cody', 'description': 'Chat with the Cody assistant', 'tag': 'cody'},
        {'name': 'manage_cody', 'description': 'Review questions and retrain Cody', 'tag': 'cody'},
    ])
    bind = op.get_bind()
    _grant(bind, 'use_cody')
    _grant(bind, 'manage_cody', only_groups_with='manage_market_signals')


def downgrade() -> None:
    """Downgrade schema."""
    _revoke(op.get_bind(), ('use_cody', 'manage_cody'))
    op.execute("DELETE FROM capabilitymaster WHERE name IN ('use_cody', 'manage_cody')")
    op.drop_table('cody_messages')
    op.drop_table('cody_conversations')
