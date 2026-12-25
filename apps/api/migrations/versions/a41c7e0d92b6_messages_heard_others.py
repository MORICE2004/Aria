"""messages remember whose words they carry

Revision ID: a41c7e0d92b6
Revises: 8150edbd309a
Create Date: 2026-12-25 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# Autogenerate renders ARIA's pgvector column as src.models.EmbeddingColumn(),
# so the module must be importable from every migration.
import src.models  # noqa: F401


revision: str = 'a41c7e0d92b6'
down_revision: Union[str, Sequence[str], None] = '8150edbd309a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('messages', sa.Column('heard_others', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('messages', sa.Column('proposal', sa.JSON(), nullable=True))
    # Nobody recorded it for the old ones, so they count as if they do.
    op.execute("UPDATE messages SET heard_others = true WHERE role = 'assistant'")


def downgrade() -> None:
    op.drop_column('messages', 'proposal')
    op.drop_column('messages', 'heard_others')
