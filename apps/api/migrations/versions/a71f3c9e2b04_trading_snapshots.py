"""trading snapshots: durable readings of the three PAPER bots

Revision ID: a71f3c9e2b04
Revises: ce0ecbc2cd7e
Create Date: 2026-11-22 21:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import src.models  # noqa: F401


revision: str = 'a71f3c9e2b04'
down_revision: Union[str, Sequence[str], None] = 'ce0ecbc2cd7e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """One new table. Purely additive: nothing existing is touched.

    Written by hand to match `TradingSnapshot` because no database was
    reachable for autogenerate. `alembic check` against a live Postgres is
    what confirms it matches the model; until that has run, treat it as
    unverified.
    """
    op.create_table(
        'trading_snapshots',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('bot_id', sa.String(length=40), nullable=False),
        sa.Column('experiment_id', sa.String(length=120), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('detail', sa.String(length=400), nullable=False),
        sa.Column('digest', sa.String(length=64), nullable=True),
        sa.Column('source_time', sa.DateTime(timezone=True), nullable=True),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('equity_usd', sa.String(length=40), nullable=True),
        sa.Column('counts_toward_total', sa.Boolean(), nullable=False),
        sa.Column('critical_problems', sa.JSON(), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=True),
        sa.Column('raw', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_trading_snapshots_bot_id', 'trading_snapshots', ['bot_id'])
    op.create_index('ix_trading_snapshots_experiment_id', 'trading_snapshots', ['experiment_id'])
    op.create_index('ix_trading_snapshots_status', 'trading_snapshots', ['status'])
    op.create_index('ix_trading_snapshots_observed_at', 'trading_snapshots', ['observed_at'])


def downgrade() -> None:
    op.drop_index('ix_trading_snapshots_observed_at', table_name='trading_snapshots')
    op.drop_index('ix_trading_snapshots_status', table_name='trading_snapshots')
    op.drop_index('ix_trading_snapshots_experiment_id', table_name='trading_snapshots')
    op.drop_index('ix_trading_snapshots_bot_id', table_name='trading_snapshots')
    op.drop_table('trading_snapshots')
