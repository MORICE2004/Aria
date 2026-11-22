"""The trading_snapshots migration matches its model.

The migration was written by hand while no Postgres was reachable for
autogenerate. This runs its upgrade() on a scratch database and asks Alembic's
own comparator whether the result differs from `TradingSnapshot`. It catches a
missing column, a wrong type or a wrong nullability.

It is not a substitute for `alembic upgrade head` on the real Postgres - SQLite
is permissive about types - which remains a commissioning step.
"""

import importlib.util
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import MetaData, create_engine

from src.db import Base
import src.models  # noqa: F401

MIGRATION = Path(__file__).parents[1] / "migrations" / "versions" / "a71f3c9e2b04_trading_snapshots.py"


def _load_migration():
    spec = importlib.util.spec_from_file_location("trading_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_creates_exactly_the_modelled_table() -> None:
    engine = create_engine("sqlite://")
    migration = _load_migration()

    with engine.begin() as conn:
        context = MigrationContext.configure(conn)
        migration.op = Operations(context)
        migration.upgrade()

        target = MetaData()
        Base.metadata.tables["trading_snapshots"].to_metadata(target)
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), target)

    relevant = [d for d in diff if "trading_snapshots" in repr(d)]
    assert relevant == [], f"migration and model disagree: {relevant}"


def test_the_migration_follows_the_current_head() -> None:
    assert _load_migration().down_revision == "ce0ecbc2cd7e"
