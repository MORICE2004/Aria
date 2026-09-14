"""Database setup (SQLAlchemy, async).

One engine for the whole app. Request handlers get a session through the
`get_session` dependency — FastAPI opens it per request and closes it after,
so sessions are never leaked or shared between requests.
"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from src.core.config import get_settings


class Base(DeclarativeBase):
    """Parent class for all database models (tables)."""


engine = create_async_engine(get_settings().database_url, echo=False)

# expire_on_commit=False: objects stay usable after commit (needed for async).
SessionMaker = async_sessionmaker(engine, expire_on_commit=False)


def _sync_sqlite_columns(connection) -> None:
    """Ensure newly added columns on existing SQLite tables are created."""
    from sqlalchemy import text
    for table_name, table in Base.metadata.tables.items():
        res = connection.execute(text(f"PRAGMA table_info({table_name})"))
        existing_cols = {row[1] for row in res.fetchall()}
        if not existing_cols:
            continue
        for col in table.columns:
            if col.name not in existing_cols:
                col_type = col.type.compile(connection.dialect)
                connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col.name} {col_type}"))


async def init_db() -> None:
    """Bring the database schema up to date."""
    from sqlalchemy import text

    from src import models  # noqa: F401  (import registers the tables on Base)

    if engine.dialect.name != "postgresql":
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_sync_sqlite_columns)
        return

    async with engine.begin() as conn:
        # pgvector must exist before any migration creates a vector column.
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))

    await run_migrations()


async def run_migrations() -> None:
    """Apply any pending Alembic migrations.

    Run in a worker thread: Alembic's runner drives its own event loop, and
    calling it from inside the running one would deadlock.
    """
    import asyncio
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    api_root = Path(__file__).resolve().parents[1]

    def _upgrade() -> None:
        config = Config(str(api_root / "alembic.ini"))
        config.set_main_option("script_location", str(api_root / "migrations"))
        command.upgrade(config, "head")

    await asyncio.to_thread(_upgrade)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one database session per request."""
    async with SessionMaker() as session:
        yield session
