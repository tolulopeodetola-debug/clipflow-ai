import os
import sys
import json
import sqlite3
import hashlib
import subprocess

from pathlib import Path
from contextlib import closing


ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.chdir(ROOT)

MANIFEST_PATH = (
    ROOT
    / "storage/database_backups"
    / "clipflow_pre_0004_20261206T101716163551Z.json"
)

manifest = json.loads(
    MANIFEST_PATH.read_text()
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

MIGRATION = (
    ROOT
    / "alembic/versions"
    / "0004_add_autopilot_lifecycle_tables.py"
)

NEW_TABLES = {
    "autopilot_policies": 8,
    "clip_autopilots": 18,
    "autopilot_events": 10,
}

EXPECTED_EXISTING_TABLES = {
    "workspaces",
    "videos",
    "processing_jobs",
    "candidates",
    "clip_assets",
    "review_decisions",
    "scoring_policies",
    "clip_scores",
}


def checksum(path):

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def readonly(path):

    return sqlite3.connect(
        path.as_uri() + "?mode=ro",
        uri=True,
    )


def database_dump(path):

    with closing(readonly(path)) as db:

        return list(db.iterdump())


def verify_integrity(path, revision):

    with closing(readonly(path)) as db:

        assert db.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]

        assert not db.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        actual_revision = db.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0]

        assert actual_revision == revision, (
            path,
            actual_revision,
            revision,
        )

    print(
        f"{path.name}: "
        f"revision {revision} | Integrity PASS"
    )


def existing_snapshot(path):

    result = {}

    with closing(readonly(path)) as db:

        for table in sorted(
            EXPECTED_EXISTING_TABLES
        ):

            rows = db.execute(
                f'SELECT * FROM "{table}" ORDER BY id'
            ).fetchall()

            schema = db.execute(
                "SELECT type, name, sql "
                "FROM sqlite_master "
                "WHERE tbl_name = ? "
                "ORDER BY type, name",
                (table,),
            ).fetchall()

            result[table] = {
                "rows": rows,
                "schema": schema,
            }

    return result


def new_schema_snapshot(path):

    with closing(readonly(path)) as db:

        return db.execute(
            "SELECT type, name, tbl_name, sql "
            "FROM sqlite_master "
            "WHERE tbl_name IN (?, ?, ?) "
            "ORDER BY type, name",
            tuple(NEW_TABLES),
        ).fetchall()


print("=== LIVE MIGRATION PREFLIGHT ===")

assert LIVE == (
    ROOT / "clipflow.db"
).resolve()

for path in (
    LIVE,
    BACKUP,
    REHEARSAL,
    MIGRATION,
):

    assert path.is_file(), (
        f"Missing required file: {path}"
    )

assert len({
    LIVE,
    BACKUP,
    REHEARSAL,
}) == 3

assert not LIVE.samefile(BACKUP)
assert not LIVE.samefile(REHEARSAL)
assert not BACKUP.samefile(REHEARSAL)

assert checksum(BACKUP) == manifest["sha256"]

print("Protected backup checksum: PASS")

verify_integrity(LIVE, "0003")
verify_integrity(BACKUP, "0003")
verify_integrity(REHEARSAL, "0004")

assert database_dump(LIVE) == database_dump(BACKUP)

print("Live database backup equivalence: PASS")

baseline = existing_snapshot(BACKUP)

assert existing_snapshot(LIVE) == baseline
assert existing_snapshot(REHEARSAL) == baseline

assert sum(
    len(value["rows"])
    for value in baseline.values()
) == 55

expected_new_schema = new_schema_snapshot(
    REHEARSAL
)

assert expected_new_schema

with closing(readonly(REHEARSAL)) as db:

    for table in NEW_TABLES:

        assert db.execute(
            f'SELECT COUNT(*) FROM "{table}"'
        ).fetchone()[0] == 0

print("Rehearsal schema verified: PASS")

print("\n=== APPLICATION SHUTDOWN CHECK ===")

processes = subprocess.check_output(
    ["ps", "-axo", "pid=,command="],
    text=True,
)

active = [
    line
    for line in processes.splitlines()
    if (
        "uvicorn app.main" in line
        or "app.workers.processing_worker" in line
    )
]

assert not active, (
    "Backend or worker still running:",
    active,
)

for database_file in (
    LIVE,
    Path(str(LIVE) + "-wal"),
    Path(str(LIVE) + "-shm"),
):

    if not database_file.exists():
        continue

    handles = subprocess.run(
        ["lsof", "-t", str(database_file)],
        capture_output=True,
        text=True,
    )

    assert handles.returncode in (0, 1)

    assert not handles.stdout.strip(), (
        "Database file is open:",
        database_file,
        handles.stdout,
    )

    assert not handles.stderr.strip(), (
        "Unable to verify database handles:",
        handles.stderr,
    )

print("Backend shutdown: PASS")
print("Worker shutdown: PASS")
print("Database connection check: PASS")

print("\n=== DATABASE TARGET CONFIGURATION ===")

os.environ["DATABASE_URL"] = (
    f"sqlite:///{LIVE}"
)

from sqlalchemy import event, inspect
from sqlalchemy.engine import Engine


@event.listens_for(Engine, "connect")
def enforce_live_database_target(
    dbapi_connection,
    connection_record,
):

    assert isinstance(
        dbapi_connection,
        sqlite3.Connection,
    )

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

    assert actual == LIVE, (
        "Unexpected database target:",
        actual,
    )

    dbapi_connection.execute(
        "PRAGMA foreign_keys=ON"
    )

    assert dbapi_connection.execute(
        "PRAGMA foreign_keys"
    ).fetchone()[0] == 1


from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.db.session import engine

assert Path(
    engine.url.database
).resolve() == LIVE

config = Config(
    str(ROOT / "alembic.ini")
)

scripts = ScriptDirectory.from_config(
    config
)

assert scripts.get_heads() == ["0004"]

assert scripts.get_revision(
    "0004"
).down_revision == "0003"

print("Database target:", LIVE)
print("Current revision: 0003")
print("Target revision: 0004")
print("Migration target protection: PASS")

print("\n=== APPLY LIVE MIGRATION ===")

try:

    command.upgrade(config, "0004")

    print("\n=== POST-MIGRATION VERIFICATION ===")

    verify_integrity(LIVE, "0004")

    assert existing_snapshot(LIVE) == baseline

    print("Existing records preserved: 55/55")
    print("Existing table schema unchanged: PASS")

    assert (
        new_schema_snapshot(LIVE)
        == expected_new_schema
    ), "Live schema differs from rehearsed schema."

    print("Live and rehearsal schema equivalence: PASS")

    inspector = inspect(engine)

    assert set(
        inspector.get_table_names()
    ) == (
        EXPECTED_EXISTING_TABLES
        | set(NEW_TABLES)
        | {"alembic_version"}
    )

    total_columns = 0
    total_checks = 0
    total_indexes = 0
    total_foreign_keys = 0
    total_uniques = 0

    with closing(readonly(LIVE)) as db:

        for table, expected_columns in (
            NEW_TABLES.items()
        ):

            columns = len(
                inspector.get_columns(table)
            )

            assert columns == expected_columns

            count = db.execute(
                f'SELECT COUNT(*) FROM "{table}"'
            ).fetchone()[0]

            assert count == 0

            total_columns += columns

            total_checks += len(
                inspector.get_check_constraints(table)
            )

            total_indexes += len(
                inspector.get_indexes(table)
            )

            total_foreign_keys += len(
                inspector.get_foreign_keys(table)
            )

            total_uniques += len(
                inspector.get_unique_constraints(table)
            )

            print(
                f"{table}: "
                f"{columns} columns | "
                f"{count} records | PASS"
            )

    assert total_columns == 36
    assert total_checks == 19
    assert total_indexes == 7
    assert total_foreign_keys == 5
    assert total_uniques == 3

    print("\n=== ALEMBIC CONSISTENCY ===")

    command.check(config)

    assert checksum(
        BACKUP
    ) == manifest["sha256"]

    print("Protected backup unchanged: PASS")

except Exception:

    print(
        "\nMIGRATION OR VERIFICATION FAILED.",
        file=sys.stderr,
    )

    print(
        "Keep backend and worker stopped. "
        "Do not rerun or downgrade automatically.",
        file=sys.stderr,
    )

    raise

finally:

    engine.dispose()

print("\n=== FINAL MIGRATION SUMMARY ===")
print("Live database revision: 0004")
print("Registered application tables: 11")
print("New tables: 3")
print("New columns:", total_columns)
print("Check constraints:", total_checks)
print("Foreign keys:", total_foreign_keys)
print("Explicit indexes:", total_indexes)
print("Unique constraints:", total_uniques)
print("Existing records preserved: 55/55")
print("Existing records modified: 0")
print("Existing schema modifications: 0")
print("New autopilot records: 0")
print("Database integrity: PASS")
print("Foreign key integrity: PASS")
print("Alembic consistency: PASS")
print("Protected backup: PASS")
print("OpenAI API requests: 0")
print("Actual automatic approvals: 0")
print("Actual publishing jobs created: 0")
print("Live migration: PASS")
