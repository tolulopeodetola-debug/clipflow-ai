from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.migration import MigrationContext

from sqlalchemy import inspect

from app.db.base import Base
from app.db.session import engine

import app.models  # noqa: F401


BACKEND_DIR = Path(__file__).resolve().parents[2]


def get_expected_revisions():
    config = Config(
        str(BACKEND_DIR / "alembic.ini")
    )

    config.set_main_option(
        "script_location",
        str(BACKEND_DIR / "alembic"),
    )

    scripts = ScriptDirectory.from_config(config)

    revisions = set(scripts.get_heads())

    if not revisions:
        raise RuntimeError(
            "No database migration revisions found."
        )

    return revisions


def init_db():
    """
    Verify database migration compatibility.

    Schema changes must be applied explicitly
    through Alembic before starting the API
    or processing worker.
    """

    expected_revisions = get_expected_revisions()

    with engine.connect() as connection:

        context = MigrationContext.configure(
            connection
        )

        current_revisions = set(
            context.get_current_heads()
        )

        if current_revisions != expected_revisions:
            raise RuntimeError(
                "Database migration mismatch. "
                f"Current: {sorted(current_revisions)}. "
                f"Expected: {sorted(expected_revisions)}. "
                "Verify the database and apply the "
                "required Alembic migrations."
            )

        existing_tables = set(
            inspect(connection).get_table_names()
        )

        expected_tables = set(
            Base.metadata.tables
        )

        missing_tables = (
            expected_tables - existing_tables
        )

        if missing_tables:
            raise RuntimeError(
                "Database schema is incomplete. "
                f"Missing tables: {sorted(missing_tables)}"
            )
