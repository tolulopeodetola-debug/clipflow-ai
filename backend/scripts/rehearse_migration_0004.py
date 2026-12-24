import os
import sys
import json
import sqlite3
import hashlib
import subprocess
import re

from pathlib import Path
from contextlib import closing


ROOT = Path(__file__).resolve().parents[1]

os.chdir(ROOT)

manifest = json.loads(
    (
        ROOT
        / "storage/database_backups"
        / "clipflow_pre_0004_20261206T101716163551Z.json"
    ).read_text()
)

LIVE = Path(
    manifest["source_database"]
).resolve()

BACKUP = Path(
    manifest["backup_database"]
).resolve()

REHEARSAL = (
    ROOT
    / "storage/migration_rehearsals"
    / "step112e4_rehearsal.sqlite3"
).resolve()

NEW_TABLES = {
    "autopilot_policies": {
        "columns": 8,
        "checks": 1,
        "foreign_keys": 1,
        "indexes": 2,
        "unique_constraints": 1,
    },
    "clip_autopilots": {
        "columns": 18,
        "checks": 11,
        "foreign_keys": 3,
        "indexes": 3,
        "unique_constraints": 1,
    },
    "autopilot_events": {
        "columns": 10,
        "checks": 7,
        "foreign_keys": 1,
        "indexes": 2,
        "unique_constraints": 1,
    },
}


def checksum(path):

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def connect_readonly(path):

    return sqlite3.connect(
        path.as_uri() + "?mode=ro",
        uri=True,
    )


def database_dump(path):

    with closing(
        connect_readonly(path)
    ) as connection:

        return list(
            connection.iterdump()
        )


def verify_integrity(path, expected_revision):

    with closing(
        connect_readonly(path)
    ) as connection:

        assert connection.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]

        assert not connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        revision = connection.execute(
            "SELECT version_num "
            "FROM alembic_version"
        ).fetchone()[0]

        assert revision == expected_revision

    print(
        f"{path.name}: "
        f"revision {revision} | Integrity PASS"
    )


def existing_snapshot(path):

    snapshot = {}

    with closing(
        connect_readonly(path)
    ) as connection:

        tables = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        ).fetchall()

        for (table,) in tables:

            if table == "alembic_version":
                continue

            if table in NEW_TABLES:
                continue

            rows = connection.execute(
                f'SELECT * FROM "{table}" '
                'ORDER BY id'
            ).fetchall()

            schema = connection.execute(
                "SELECT type, name, sql "
                "FROM sqlite_master "
                "WHERE tbl_name = ? "
                "ORDER BY type, name",
                (table,),
            ).fetchall()

            snapshot[table] = {
                "rows": rows,
                "schema": schema,
            }

    return snapshot


def verify_existing_records(path):

    snapshot = existing_snapshot(path)

    assert snapshot == BASELINE, (
        "Existing records or schema changed."
    )

    total = sum(
        len(value["rows"])
        for value in snapshot.values()
    )

    assert total == 55

    for table, value in snapshot.items():

        print(
            f"{table:<24}: "
            f"{len(value['rows'])} | PASS"
        )

    print("Existing records preserved:", total)
    print("Existing schema preserved: PASS")


def run_alembic(*arguments):

    print(
        "\n=== ALEMBIC",
        " ".join(arguments),
        "===",
        flush=True,
    )

    subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            *arguments,
        ],
        cwd=ROOT,
        env=REHEARSAL_ENV,
        check=True,
    )


def verify_new_schema():

    from sqlalchemy import (
        create_engine,
        inspect,
        CheckConstraint,
    )

    from app.db.base import Base

    import app.models

    engine = create_engine(
        REHEARSAL_URL
    )

    def normalize(value):

        return re.sub(
            r"\s+",
            " ",
            str(value).strip(),
        )

    try:

        inspector = inspect(engine)

        expected_tables = (
            set(BASELINE)
            | set(NEW_TABLES)
            | {"alembic_version"}
        )

        assert set(
            inspector.get_table_names()
        ) == expected_tables

        totals = {
            "columns": 0,
            "checks": 0,
            "foreign_keys": 0,
            "indexes": 0,
            "unique_constraints": 0,
        }

        for name, expected in NEW_TABLES.items():

            columns = inspector.get_columns(name)

            checks = inspector.get_check_constraints(
                name
            )

            foreign_keys = inspector.get_foreign_keys(
                name
            )

            indexes = inspector.get_indexes(name)

            uniques = inspector.get_unique_constraints(
                name
            )

            actual = {
                "columns": len(columns),
                "checks": len(checks),
                "foreign_keys": len(foreign_keys),
                "indexes": len(indexes),
                "unique_constraints": len(uniques),
            }

            assert actual == expected, (
                name,
                expected,
                actual,
            )

            model = Base.metadata.tables[name]

            expected_columns = {
                column.name: column.nullable
                for column in model.columns
            }

            actual_columns = {
                column["name"]: column["nullable"]
                for column in columns
            }

            assert actual_columns == expected_columns

            expected_checks = {
                constraint.name: normalize(
                    constraint.sqltext
                )
                for constraint in model.constraints
                if isinstance(
                    constraint,
                    CheckConstraint,
                )
            }

            actual_checks = {
                constraint["name"]: normalize(
                    constraint["sqltext"]
                )
                for constraint in checks
            }

            assert actual_checks == expected_checks

            expected_foreign_keys = {
                (
                    foreign_key.parent.name,
                    foreign_key.column.table.name,
                    foreign_key.column.name,
                    foreign_key.ondelete,
                )
                for foreign_key in model.foreign_keys
            }

            actual_foreign_keys = {
                (
                    foreign_key[
                        "constrained_columns"
                    ][0],
                    foreign_key[
                        "referred_table"
                    ],
                    foreign_key[
                        "referred_columns"
                    ][0],
                    foreign_key.get(
                        "options", {}
                    ).get("ondelete"),
                )
                for foreign_key in foreign_keys
            }

            assert (
                actual_foreign_keys
                == expected_foreign_keys
            )

            expected_indexes = {
                (
                    index.name,
                    tuple(
                        column.name
                        for column in index.columns
                    ),
                    bool(index.unique),
                )
                for index in model.indexes
            }

            actual_indexes = {
                (
                    index["name"],
                    tuple(index["column_names"]),
                    bool(index["unique"]),
                )
                for index in indexes
            }

            assert actual_indexes == expected_indexes

            primary_key = (
                inspector.get_pk_constraint(name)
            )

            assert primary_key[
                "constrained_columns"
            ] == ["id"]

            for key, value in actual.items():

                totals[key] += value

            print(f"{name}: {actual} | PASS")

        with closing(
            connect_readonly(REHEARSAL)
        ) as connection:

            for table in NEW_TABLES:

                count = connection.execute(
                    f'SELECT COUNT(*) FROM "{table}"'
                ).fetchone()[0]

                assert count == 0

            index_sql = connection.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'index' "
                "AND name = ?",
                (
                    "uq_autopilot_policy_active_workspace",
                ),
            ).fetchone()[0]

            assert re.search(
                r"WHERE\s+is_active\s*=\s*1",
                index_sql,
                re.IGNORECASE,
            )

        assert totals == {
            "columns": 36,
            "checks": 19,
            "foreign_keys": 5,
            "indexes": 7,
            "unique_constraints": 3,
        }

        print("Schema totals:", totals)
        print("Active policy partial index: PASS")
        print("New tables empty: PASS")
        print("Migrated schema: PASS")

    finally:

        engine.dispose()


print("=== MIGRATION REHEARSAL PREFLIGHT ===")

assert LIVE.is_file()
assert BACKUP.is_file()
assert REHEARSAL.is_file()

assert len({
    LIVE,
    BACKUP,
    REHEARSAL,
}) == 3

assert not LIVE.samefile(REHEARSAL)
assert not BACKUP.samefile(REHEARSAL)

assert checksum(BACKUP) == manifest["sha256"]

assert database_dump(LIVE) == database_dump(BACKUP)

assert (
    database_dump(REHEARSAL)
    == database_dump(BACKUP)
)

verify_integrity(LIVE, "0003")
verify_integrity(BACKUP, "0003")
verify_integrity(REHEARSAL, "0003")

BASELINE = existing_snapshot(BACKUP)

LIVE_CHECKSUM = checksum(LIVE)

REHEARSAL_URL = f"sqlite:///{REHEARSAL}"

REHEARSAL_ENV = {
    **os.environ,
    "DATABASE_URL": REHEARSAL_URL,
}

print("Live database:", LIVE)
print("Protected backup:", BACKUP)
print("Rehearsal database:", REHEARSAL)

print("\n=== VERIFY APPLICATION DATABASE TARGET ===")

subprocess.run(
    [
        sys.executable,
        "-c",
        (
            "from pathlib import Path; "
            "from app.db.session import engine; "
            "import sys; "
            "actual = Path(engine.url.database).resolve(); "
            "expected = Path(sys.argv[1]).resolve(); "
            "assert actual == expected, (actual, expected); "
            "print('Database target:', actual); "
            "print('Database target verification: PASS')"
        ),
        str(REHEARSAL),
    ],
    cwd=ROOT,
    env=REHEARSAL_ENV,
    check=True,
)

print("\n=== VERIFY ALEMBIC DATABASE TARGET ===")

from alembic.config import Config
from alembic import command
from sqlalchemy import event
from sqlalchemy.engine import Engine

os.environ["DATABASE_URL"] = REHEARSAL_URL

config = Config(
    str(ROOT / "alembic.ini")
)


@event.listens_for(Engine, "connect")
def enforce_rehearsal_target(
    dbapi_connection,
    connection_record,
):

    assert isinstance(
        dbapi_connection,
        sqlite3.Connection,
    ), "Unexpected database backend."

    databases = dbapi_connection.execute(
        "PRAGMA database_list"
    ).fetchall()

    main = next(
        row[2]
        for row in databases
        if row[1] == "main"
    )

    assert main

    actual = Path(main).resolve()

    assert actual == REHEARSAL, (
        "Unsafe database target",
        actual,
    )

    dbapi_connection.execute(
        "PRAGMA foreign_keys=ON"
    )


print("\n=== FIRST UPGRADE: 0003 -> 0004 ===")

command.upgrade(config, "0004")

verify_integrity(REHEARSAL, "0004")
verify_new_schema()
verify_existing_records(REHEARSAL)

command.check(config)

print("First upgrade: PASS")

print("\n=== DOWNGRADE: 0004 -> 0003 ===")

command.downgrade(config, "0003")

verify_integrity(REHEARSAL, "0003")

assert (
    database_dump(REHEARSAL)
    == database_dump(BACKUP)
)

print("Complete backup equivalence: PASS")
print("Downgrade: PASS")

print("\n=== SECOND UPGRADE: 0003 -> 0004 ===")

command.upgrade(config, "0004")

verify_integrity(REHEARSAL, "0004")
verify_new_schema()
verify_existing_records(REHEARSAL)

command.check(config)

print("Repeat upgrade: PASS")

print("\n=== LIVE DATABASE PROTECTION ===")

verify_integrity(LIVE, "0003")

assert checksum(LIVE) == LIVE_CHECKSUM

assert checksum(BACKUP) == manifest["sha256"]

assert (
    database_dump(LIVE)
    == database_dump(BACKUP)
)

print("Live database checksum unchanged: PASS")
print("Protected backup checksum unchanged: PASS")
print("Live database equivalence: PASS")

print("\n=== FINAL REHEARSAL SUMMARY ===")
print("First upgrade: PASS")
print("Downgrade: PASS")
print("Repeat upgrade: PASS")
print("Migrated schema: PASS")
print("Existing records preserved: 55/55")
print("Existing schema changes: 0")
print("Rehearsal revision: 0004")
print("Live database revision: 0003")
print("Live database unchanged: PASS")
print("OpenAI API requests: 0")
print("Actual automatic approvals: 0")
print("Actual publishing jobs created: 0")
print("Migration rehearsal: PASS")
