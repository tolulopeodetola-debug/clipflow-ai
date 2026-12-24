import hashlib
import json
import os
import re
import sqlite3
import sys

from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(BACKEND_DIR))

os.chdir(BACKEND_DIR)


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

LIVE = (BACKEND_DIR / "clipflow.db").resolve()


def sha256(path):

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def connect_readonly(path):

    return sqlite3.connect(
        path.as_uri() + "?mode=ro",
        uri=True,
    )


def normalize_sql(value):

    return re.sub(
        r"\s+",
        "",
        str(value),
    ).lower()


def inspect_database(path):

    with connect_readonly(path) as db:

        assert db.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]

        assert not db.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        revision = db.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0]

        schema = db.execute(
            """
            SELECT type, name, tbl_name, sql
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
            ORDER BY type, name
            """
        ).fetchall()

        tables = [
            row[1]
            for row in schema
            if row[0] == "table"
        ]

        records = {}

        for table in tables:

            quoted = '"' + table.replace('"', '""') + '"'

            rows = db.execute(
                f"SELECT * FROM {quoted}"
            ).fetchall()

            records[table] = sorted(
                rows,
                key=repr,
            )

        return {
            "revision": revision,
            "schema": schema,
            "records": records,
            "dump": list(db.iterdump()),
        }


assert BACKUP.is_file()
assert MANIFEST.is_file()
assert LIVE.is_file()

assert len({
    BACKUP,
    LIVE,
    REHEARSAL,
}) == 3

assert not REHEARSAL.exists(), (
    "Rehearsal database already exists. "
    "Stop and inspect the existing rehearsal."
)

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

baseline = inspect_database(BACKUP)

live_before = inspect_database(LIVE)

assert baseline["revision"] == "0004"

assert baseline["dump"] == live_before["dump"]

assert "autopilot_retries" not in baseline["records"]

business_count = sum(
    len(rows)
    for table, rows in baseline["records"].items()
    if table != "alembic_version"
)

assert business_count == 55

print("Backup verification: PASS")
print("Existing business records:", business_count)


REHEARSAL.parent.mkdir(
    parents=True,
    exist_ok=True,
)

source = connect_readonly(BACKUP)

destination = sqlite3.connect(REHEARSAL)

try:

    source.backup(destination)

finally:

    destination.close()

    source.close()


assert inspect_database(
    REHEARSAL
)["dump"] == baseline["dump"]

print("Isolated database creation: PASS")


# Set the rehearsal database before importing
# the application's database configuration.

os.environ["DATABASE_URL"] = (
    f"sqlite:///{REHEARSAL}"
)


from sqlalchemy import event, inspect
from sqlalchemy import CheckConstraint
from sqlalchemy import UniqueConstraint

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.db.session import engine
from app.models import AutopilotRetry


assert engine.dialect.name == "sqlite"

assert Path(
    engine.url.database
).resolve() == REHEARSAL


@event.listens_for(engine, "connect")
def protect_rehearsal_connection(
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

        assert Path(main).resolve() == REHEARSAL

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


def verify_upgrade():

    upgraded = inspect_database(REHEARSAL)

    assert upgraded["revision"] == "0005"

    assert set(upgraded["records"]) == (
        set(baseline["records"])
        | {"autopilot_retries"}
    )

    for table, rows in baseline["records"].items():

        if table == "alembic_version":

            continue

        assert upgraded["records"][table] == rows, table

    old_schema = [
        row
        for row in upgraded["schema"]
        if row[2] != "autopilot_retries"
    ]

    assert old_schema == baseline["schema"]

    assert upgraded["records"]["autopilot_retries"] == []

    inspector = inspect(engine)

    table = AutopilotRetry.__table__

    columns = inspector.get_columns(
        "autopilot_retries"
    )

    assert len(columns) == 11

    assert {
        column["name"]
        for column in columns
    } == set(table.columns.keys())

    for column in columns:

        model_column = table.columns[
            column["name"]
        ]

        assert (
            column["nullable"]
            == model_column.nullable
        )

        assert normalize_sql(
            column["type"].compile(
                dialect=engine.dialect
            )
        ) == normalize_sql(
            model_column.type.compile(
                dialect=engine.dialect
            )
        )

    expected_checks = {
        constraint.name: normalize_sql(
            constraint.sqltext
        )
        for constraint in table.constraints
        if isinstance(
            constraint,
            CheckConstraint,
        )
    }

    actual_checks = {
        constraint["name"]: normalize_sql(
            constraint["sqltext"]
        )
        for constraint in inspector.get_check_constraints(
            "autopilot_retries"
        )
    }

    assert actual_checks == expected_checks

    expected_unique = {
        (
            constraint.name,
            tuple(constraint.columns.keys()),
        )
        for constraint in table.constraints
        if isinstance(
            constraint,
            UniqueConstraint,
        )
    }

    actual_unique = {
        (
            constraint["name"],
            tuple(constraint["column_names"]),
        )
        for constraint in inspector.get_unique_constraints(
            "autopilot_retries"
        )
    }

    assert actual_unique == expected_unique

    expected_indexes = {
        (
            index.name,
            tuple(index.columns.keys()),
            bool(index.unique),
        )
        for index in table.indexes
    }

    actual_indexes = {
        (
            index["name"],
            tuple(index["column_names"]),
            bool(index["unique"]),
        )
        for index in inspector.get_indexes(
            "autopilot_retries"
        )
    }

    assert actual_indexes == expected_indexes

    foreign_keys = {
        (
            tuple(fk["constrained_columns"]),
            fk["referred_table"],
            tuple(fk["referred_columns"]),
            fk.get("options", {}).get("ondelete"),
        )
        for fk in inspector.get_foreign_keys(
            "autopilot_retries"
        )
    }

    assert foreign_keys == {
        (
            ("clip_asset_id",),
            "clip_assets",
            ("id",),
            "CASCADE",
        ),
        (
            ("policy_id",),
            "autopilot_policies",
            ("id",),
            "CASCADE",
        ),
    }

    assert inspector.get_pk_constraint(
        "autopilot_retries"
    )["constrained_columns"] == ["id"]

    command.check(config)

    print("Existing records preserved: 55/55")
    print("Existing schema unchanged: PASS")
    print("Retry table empty: PASS")
    print("Column definitions: 11/11")
    print("Check constraints: 5/5")
    print("Unique constraints: 1/1")
    print("Foreign keys: 2/2")
    print("Indexes: 2/2")
    print("Primary key: PASS")
    print("Alembic schema consistency: PASS")

    return upgraded


print("\n=== FIRST UPGRADE ===")

command.upgrade(
    config,
    "0005",
)

first_upgrade = verify_upgrade()


print("\n=== DOWNGRADE ===")

command.downgrade(
    config,
    "0004",
)

downgraded = inspect_database(REHEARSAL)

assert downgraded["revision"] == "0004"

assert downgraded["dump"] == baseline["dump"]

print("Exact original database restoration: PASS")


print("\n=== SECOND UPGRADE ===")

command.upgrade(
    config,
    "0005",
)

second_upgrade = verify_upgrade()

assert second_upgrade["dump"] == first_upgrade["dump"]

print("Migration reproducibility: PASS")


print("\n=== FINAL SAFETY VERIFICATION ===")

assert sha256(BACKUP) == EXPECTED_SHA256

live_after = inspect_database(LIVE)

assert live_after["revision"] == "0004"

assert live_after["dump"] == live_before["dump"]

engine.dispose()

print("Original backup unchanged: PASS")
print("Live database unchanged: PASS")
print("Live database revision: 0004")
print("Rehearsal database revision: 0005")
print("Rehearsal database:", REHEARSAL)
print("MIGRATION 0005 REHEARSAL: PASS")
