import os
import sys
import json
import re
import sqlite3
import tempfile
import subprocess

from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine, inspect, text

from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata

from app.db.base import Base
from app.db.session import engine

import app.models


def normalize_sql(value):
    if value is None:
        return None

    return re.sub(r"\s+", "", str(value))


def normalize_items(items):
    return sorted(
        items,
        key=lambda item: json.dumps(
            item,
            sort_keys=True,
            default=str,
        ),
    )


def schema_snapshot(database_engine):
    inspector = inspect(database_engine)

    snapshot = {}

    tables = set(inspector.get_table_names())
    tables.discard("alembic_version")

    for table in sorted(tables):

        columns = []

        for column in inspector.get_columns(table):
            columns.append({
                "name": column["name"],
                "type": str(column["type"]),
                "nullable": column["nullable"],
                "default": normalize_sql(
                    column.get("default")
                ),
                "primary_key": column.get(
                    "primary_key", 0
                ),
            })

        primary_key = inspector.get_pk_constraint(
            table
        )

        foreign_keys = normalize_items([
            {
                "name": item.get("name"),
                "columns": item["constrained_columns"],
                "referred_table": item["referred_table"],
                "referred_columns": item["referred_columns"],
                "options": item.get("options", {}),
            }
            for item in inspector.get_foreign_keys(table)
        ])

        unique_constraints = normalize_items([
            {
                "name": item.get("name"),
                "columns": item["column_names"],
            }
            for item in inspector.get_unique_constraints(
                table
            )
        ])

        check_constraints = normalize_items([
            {
                "name": item.get("name"),
                "sqltext": normalize_sql(
                    item["sqltext"]
                ),
            }
            for item in inspector.get_check_constraints(
                table
            )
        ])

        indexes = normalize_items([
            {
                "name": item["name"],
                "columns": item["column_names"],
                "unique": bool(item["unique"]),
            }
            for item in inspector.get_indexes(table)
        ])

        snapshot[table] = {
            "columns": columns,
            "primary_key": primary_key,
            "foreign_keys": foreign_keys,
            "unique_constraints": unique_constraints,
            "check_constraints": check_constraints,
            "indexes": indexes,
        }

    return snapshot


def get_record_counts(database_engine):
    inspector = inspect(database_engine)

    tables = sorted(
        set(inspector.get_table_names())
        - {"alembic_version"}
    )

    counts = {}

    with database_engine.connect() as connection:
        for table in tables:

            quoted = (
                database_engine.dialect
                .identifier_preparer.quote(table)
            )

            counts[table] = connection.execute(
                text(f"SELECT COUNT(*) FROM {quoted}")
            ).scalar_one()

    return counts


def verify_integrity(database_engine):
    with database_engine.connect() as connection:

        integrity = connection.execute(
            text("PRAGMA integrity_check")
        ).scalars().all()

        violations = connection.execute(
            text("PRAGMA foreign_key_check")
        ).fetchall()

        assert integrity == ["ok"], integrity
        assert not violations, violations


def main():
    if engine.dialect.name != "sqlite":
        raise RuntimeError(
            "This baseline verifier expects SQLite."
        )

    source_path = Path(
        engine.url.database
    ).resolve()

    if not source_path.is_file():
        raise RuntimeError(
            f"Database not found: {source_path}"
        )

    with tempfile.TemporaryDirectory(
        prefix="clipflow_verify_baseline_"
    ) as directory:

        directory = Path(directory)

        existing_copy = directory / "existing.db"
        baseline_db = directory / "baseline.db"

        # Read-only access to the application database.
        source = sqlite3.connect(
            source_path.as_uri() + "?mode=ro",
            uri=True,
            timeout=30,
        )

        destination = sqlite3.connect(
            existing_copy,
            timeout=30,
        )

        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()

        print("\n=== DATABASE ISOLATION ===")
        print("Application database:", source_path)
        print("Verification copy:", existing_copy)
        print("Migration database:", baseline_db)
        print("Read-only source access: PASS")

        env = os.environ.copy()

        env["DATABASE_URL"] = (
            f"sqlite:///{baseline_db}"
        )

        subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "upgrade",
                "0001",
            ],
            cwd=BACKEND_DIR,
            env=env,
            check=True,
        )

        existing_engine = create_engine(
            f"sqlite:///{existing_copy}"
        )

        baseline_engine = create_engine(
            f"sqlite:///{baseline_db}"
        )

        try:
            existing_schema = schema_snapshot(
                existing_engine
            )

            baseline_schema = schema_snapshot(
                baseline_engine
            )

            expected_tables = set(
                Base.metadata.tables
            )

            assert (
                set(existing_schema)
                == expected_tables
            )

            assert (
                set(baseline_schema)
                == expected_tables
            )

            print("\n=== SCHEMA COMPARISON ===")

            differences = []

            for table in sorted(expected_tables):

                for section in existing_schema[table]:

                    actual = existing_schema[
                        table
                    ][section]

                    expected = baseline_schema[
                        table
                    ][section]

                    if actual != expected:

                        differences.append({
                            "table": table,
                            "section": section,
                            "existing": actual,
                            "baseline": expected,
                        })

                table_matches = not any(
                    item["table"] == table
                    for item in differences
                )

                print(
                    f"{table}: "
                    f"{'PASS' if table_matches else 'FAIL'}"
                )

            if differences:

                print("\n=== SCHEMA DIFFERENCES ===")

                print(json.dumps(
                    differences,
                    indent=2,
                    default=str,
                ))

                raise RuntimeError(
                    "Existing schema differs from "
                    "migration baseline."
                )

            print("\n=== ORM COMPARISON ===")

            with existing_engine.connect() as connection:

                migration_context = (
                    MigrationContext.configure(
                        connection,
                        opts={
                            "compare_type": True,
                            "compare_server_default": True,
                        },
                    )
                )

                orm_differences = compare_metadata(
                    migration_context,
                    Base.metadata,
                )

                assert not orm_differences, (
                    orm_differences
                )

            print("ORM comparison: PASS")

            print("\n=== EXISTING RECORD COUNTS ===")

            counts = get_record_counts(
                existing_engine
            )

            for table, count in counts.items():
                print(f"{table}: {count}")

            print(
                "Total records:",
                sum(counts.values()),
            )

            verify_integrity(existing_engine)
            verify_integrity(baseline_engine)

            print("\n=== FINAL VALIDATION ===")
            print("Table definitions: PASS")
            print("Column definitions: PASS")
            print("Primary keys: PASS")
            print("Foreign keys: PASS")
            print("Unique constraints: PASS")
            print("Check constraints: PASS")
            print("Indexes: PASS")
            print("ORM schema comparison: PASS")
            print("Database integrity: PASS")
            print("Foreign key integrity: PASS")

        finally:
            existing_engine.dispose()
            baseline_engine.dispose()

    engine.dispose()

    print("\nMigration baseline verification: PASSED")
    print("Existing application database: UNCHANGED")


if __name__ == "__main__":
    main()
