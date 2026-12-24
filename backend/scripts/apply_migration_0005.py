import hashlib
import json
import os
import sqlite3
import subprocess
import sys

from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(BACKEND_DIR))

os.chdir(BACKEND_DIR)


LIVE = (
    BACKEND_DIR / "clipflow.db"
).resolve()

BACKUP = (
    BACKEND_DIR
    / "storage/database_backups"
    / "clipflow_pre_0005_20261206T111814020343Z.sqlite3"
).resolve()

MANIFEST = BACKUP.with_suffix(".json")

REHEARSAL = (
    BACKEND_DIR
    / "storage/migration_rehearsals"
    / "step117c3b_rehearsal.sqlite3"
).resolve()

EXPECTED_SHA256 = (
    "3c4005b510c85dfe7d9ee1e59fe25d17"
    "b6598fcbc5850e013d7f8d4bc346157c"
)


def sha256(path):

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def inspect_database(path):

    connection = sqlite3.connect(
        path.as_uri() + "?mode=ro",
        uri=True,
    )

    try:

        connection.execute("BEGIN")

        assert connection.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]

        assert not connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        revision = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0]

        schema = connection.execute(
            """
            SELECT type, name, tbl_name, sql
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
            ORDER BY type, name
            """
        ).fetchall()

        records = {}

        for row in schema:

            if row[0] != "table":

                continue

            table = row[1]

            quoted = (
                '"'
                + table.replace('"', '""')
                + '"'
            )

            records[table] = sorted(
                connection.execute(
                    f"SELECT * FROM {quoted}"
                ).fetchall(),
                key=repr,
            )

        return {
            "revision": revision,
            "schema": schema,
            "records": records,
            "dump": list(
                connection.iterdump()
            ),
        }

    finally:

        connection.close()


def verify_processes_stopped():

    result = subprocess.run(
        ["ps", "-axo", "pid=,command="],
        capture_output=True,
        text=True,
        check=True,
    )

    running = []

    for line in result.stdout.splitlines():

        if (
            "uvicorn app.main:app" in line
            or "app.workers.processing_worker" in line
            or "app.workers.autopilot_worker" in line
        ):

            running.append(line.strip())

    assert not running, (
        "Backend or worker processes still running:\n"
        + "\n".join(running)
    )

    for path in (
        LIVE,
        Path(str(LIVE) + "-wal"),
        Path(str(LIVE) + "-shm"),
        Path(str(LIVE) + "-journal"),
    ):

        if not path.exists():

            continue

        result = subprocess.run(
            ["lsof", "-t", str(path)],
            capture_output=True,
            text=True,
        )

        assert result.returncode in (0, 1)

        assert not result.stderr.strip(), (
            result.stderr
        )

        assert not result.stdout.strip(), (
            f"Database file is in use: {path}"
        )


print("=== LIVE MIGRATION PREFLIGHT ===")

assert LIVE.is_file()

assert BACKUP.is_file()

assert MANIFEST.is_file()

assert REHEARSAL.is_file()

assert len({
    LIVE,
    BACKUP,
    REHEARSAL,
}) == 3

verify_processes_stopped()

print("Backend and workers stopped: PASS")
print("Database file handles released: PASS")


manifest = json.loads(
    MANIFEST.read_text()
)

assert Path(
    manifest["source_database"]
).resolve() == LIVE

assert Path(
    manifest["backup_database"]
).resolve() == BACKUP

assert manifest["revision"] == "0004"

assert manifest["sha256"] == EXPECTED_SHA256

assert sha256(BACKUP) == EXPECTED_SHA256

print("Verified backup SHA256: PASS")


baseline = inspect_database(BACKUP)

live_before = inspect_database(LIVE)

rehearsal = inspect_database(REHEARSAL)

assert baseline["revision"] == "0004"

assert live_before["revision"] == "0004"

assert rehearsal["revision"] == "0005"

assert live_before["dump"] == baseline["dump"], (
    "Live database has changed since backup."
)

assert "autopilot_retries" not in (
    live_before["records"]
)

assert rehearsal["records"][
    "autopilot_retries"
] == []

business_count = sum(
    len(rows)
    for table, rows in baseline["records"].items()
    if table != "alembic_version"
)

assert business_count == 55

print("Live database matches backup: PASS")
print("Existing business records:", business_count)
print("Rehearsal revision verified: PASS")


os.environ["DATABASE_URL"] = (
    f"sqlite:///{LIVE}"
)


from sqlalchemy import event, inspect

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.db.session import engine
from app.models import AutopilotRetry


assert engine.dialect.name == "sqlite"

assert Path(
    engine.url.database
).resolve() == LIVE


@event.listens_for(engine, "connect")
def protect_live_connection(
    dbapi_connection,
    connection_record,
):

    cursor = dbapi_connection.cursor()

    try:

        databases = cursor.execute(
            "PRAGMA database_list"
        ).fetchall()

        main = next(
            row[2]
            for row in databases
            if row[1] == "main"
        )

        assert Path(main).resolve() == LIVE

        cursor.execute(
            "PRAGMA foreign_keys=ON"
        )

        assert cursor.execute(
            "PRAGMA foreign_keys"
        ).fetchone()[0] == 1

    finally:

        cursor.close()


engine.dispose()

config = Config(
    str(BACKEND_DIR / "alembic.ini")
)

config.set_main_option(
    "sqlalchemy.url",
    os.environ["DATABASE_URL"],
)

assert ScriptDirectory.from_config(
    config
).get_heads() == ["0005"]

print("Migration head verified: PASS")
print("Database target verified: PASS")


print("\n=== APPLYING LIVE MIGRATION 0005 ===")

try:

    command.upgrade(
        config,
        "0005",
    )

    live_after = inspect_database(LIVE)

    assert live_after["revision"] == "0005"

    assert live_after["schema"] == (
        rehearsal["schema"]
    )

    assert live_after["records"] == (
        rehearsal["records"]
    )

    for table, rows in baseline["records"].items():

        if table == "alembic_version":

            continue

        assert live_after["records"][table] == rows

    assert live_after["records"][
        "autopilot_retries"
    ] == []

    inspector = inspect(engine)

    assert len(
        inspector.get_columns(
            "autopilot_retries"
        )
    ) == 11

    assert len(
        inspector.get_check_constraints(
            "autopilot_retries"
        )
    ) == 5

    assert len(
        inspector.get_foreign_keys(
            "autopilot_retries"
        )
    ) == 2

    assert len(
        inspector.get_unique_constraints(
            "autopilot_retries"
        )
    ) == 1

    assert len(
        inspector.get_indexes(
            "autopilot_retries"
        )
    ) == 2

    command.check(config)

    assert sha256(BACKUP) == EXPECTED_SHA256

    print("\n=== FINAL LIVE VERIFICATION ===")

    print("Live revision: 0005")
    print("Existing business records: 55/55")
    print("Existing records unchanged: PASS")
    print("Live schema matches rehearsal: PASS")
    print("Live records match rehearsal: PASS")
    print("Retry table created: PASS")
    print("Retry table records: 0")
    print("Columns: 11/11")
    print("Check constraints: 5/5")
    print("Foreign keys: 2/2")
    print("Unique constraints: 1/1")
    print("Indexes: 2/2")
    print("Database integrity: PASS")
    print("Foreign key integrity: PASS")
    print("Original backup unchanged: PASS")
    print("Alembic schema consistency: PASS")
    print("LIVE MIGRATION 0005: PASS")

except Exception:

    print("\nLIVE MIGRATION VERIFICATION FAILED.")
    print("Keep the backend and workers stopped.")
    print("Do not rerun the migration.")
    print("Do not delete or restore database files.")
    print("Inspect the failure before recovery.")

    raise

finally:

    engine.dispose()
