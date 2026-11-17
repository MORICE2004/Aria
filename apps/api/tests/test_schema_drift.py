"""The database must have what the models say it has.

This bug has shipped three times: a model gains a column, nobody writes a
migration, and the suite stays green because SQLite builds its schema straight
from the models. On the real Postgres every query touching that table fails.

These tests pin the detector that the readiness check now relies on. They build
a real database, damage it the way a missing migration does, and require the
damage to be named.
"""

from sqlalchemy import create_engine, text

from src import models  # noqa: F401  (registers the tables)
from src.db import Base, missing_from_database


def _database():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def test_a_database_built_from_the_models_is_missing_nothing() -> None:
    with _database().connect() as connection:
        assert missing_from_database(connection) == []


def test_a_column_added_without_a_migration_is_named() -> None:
    """The exact failure: `contacts.language_preference` existed only in code."""
    engine = _database()
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE contacts DROP COLUMN language_preference"))

    with engine.connect() as connection:
        assert missing_from_database(connection) == ["contacts.language_preference"]


def test_a_table_added_without_a_migration_is_named() -> None:
    engine = _database()
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE shadow_evaluations"))

    with engine.connect() as connection:
        assert missing_from_database(connection) == ["shadow_evaluations"]


def test_a_missing_table_is_reported_once_not_once_per_column() -> None:
    """Otherwise one forgotten table buries everything else in the report."""
    engine = _database()
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE shadow_evaluations"))
        connection.execute(text("ALTER TABLE contacts DROP COLUMN language_preference"))

    with engine.connect() as connection:
        assert sorted(missing_from_database(connection)) == [
            "contacts.language_preference",
            "shadow_evaluations",
        ]


def test_extra_columns_in_the_database_are_not_a_problem() -> None:
    """A column the code no longer reads breaks nothing, and must not page him."""
    engine = _database()
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE contacts ADD COLUMN legacy_note TEXT"))

    with engine.connect() as connection:
        assert missing_from_database(connection) == []
