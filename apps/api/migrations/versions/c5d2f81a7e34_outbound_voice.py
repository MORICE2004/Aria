"""an outbound message can be said instead of written

Revision ID: c5d2f81a7e34
Revises: a41c7e0d92b6
Create Date: 2026-12-25 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c5d2f81a7e34'
down_revision: Union[str, Sequence[str], None] = 'a41c7e0d92b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('outbound_messages', sa.Column('voice', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column('outbound_messages', 'voice')
