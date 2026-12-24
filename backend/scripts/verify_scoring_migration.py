import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

os.chdir(BACKEND_DIR)

sys.path.insert(0, str(BACKEND_DIR))

BACKUP = (
    BACKEND_DIR
    / "backups/scoring"
    / "clipflow_before_0002_20261205_005556_285546.db"
)

MANIFEST = BACKUP.with_suffix(".json")

EXPECTED_CHECKSUM = (
    "60ad4e342a53933f1bc541d0fe6e1693eaa07b95948a69df5cd1fd57a1d5db95"
)

EXPECTED_COUNTS = {
    "workspaces": 1,
    "videos": 3,
    "processing_jobs": 3,
    "candidates": 12,
    "clip_assets": 6,
    "review_decisions": 14,
}

NEW_TABLES = {
    "scoring_policies",
    "clip_scores",
}


def checksum(path):

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def snapshot(connection):

    result = {}

    for table in EXPECTED_COUNTS:

        rows = connection.execute(
            f'SELECT * FROM "{table}" ORDER BY id'
        ).fetchall()

        payload = json.dumps(
            rows,
            default=str,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

        result[table] = {
            "count": len(rows),
            "sha256": hashlib.sha256(
                payload
            ).hexdigest(),
        }

    return result


def run_command(args, env, expected_success=True):

    result = subprocess.run(
        [sys.executable, *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )

    output = result.stdout + result.stderr

    if expected_success and result.returncode != 0:

        print(output)

        raise RuntimeError(
            f"Command failed: {args}"
        )

    if not expected_success:

        assert result.returncode != 0, (
            "Command unexpectedly succeeded."
        )

    return output


def verify_database(
    path,
    expected_revision,
    expected_snapshot,
    scoring_tables_expected,
):

    with sqlite3.connect(path) as connection:

        revision = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0]

        assert revision == expected_revision

        tables = {
            row[0]
            for row in connection.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                AND name NOT LIKE 'sqlite_%'
            """)
        }

        expected_tables = (
            set(EXPECTED_COUNTS)
            | {"alembic_version"}
        )

        if scoring_tables_expected:

            expected_tables |= NEW_TABLES

        assert tables == expected_tables, tables

        assert connection.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]

        assert not connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        assert snapshot(connection) == expected_snapshot

    print(
        f"Revision {expected_revision}: "
        "schema, records and integrity PASS"
    )


def main():

    print("\n=== BACKUP VERIFICATION ===")

    assert BACKUP.is_file()
    assert MANIFEST.is_file()

    manifest = json.loads(
        MANIFEST.read_text(encoding="utf-8")
    )

    assert checksum(BACKUP) == EXPECTED_CHECKSUM
    assert manifest["sha256"] == EXPECTED_CHECKSUM

    expected_snapshot = manifest["tables"]

    assert {
        table: data["count"]
        for table, data in expected_snapshot.items()
    } == EXPECTED_COUNTS

    print("Backup checksum: PASS")
    print("Backup manifest: PASS")

    with tempfile.TemporaryDirectory(
        prefix="clipflow_scoring_"
    ) as temp_dir:

        database = Path(temp_dir) / "isolated.db"

        shutil.copy2(BACKUP, database)

        env = os.environ.copy()

        env["DATABASE_URL"] = (
            f"sqlite:///{database}"
        )

        print("\n=== ISOLATED DATABASE ===")

        verify_database(
            database,
            "0001",
            expected_snapshot,
            False,
        )

        print("\n=== STARTUP PROTECTION ===")

        startup_command = [
            "-c",
            (
                "from app.db.init_db import init_db; "
                "init_db(); "
                "print('Startup validation passed')"
            ),
        ]

        output = run_command(
            startup_command,
            env,
            expected_success=False,
        )

        assert "migration mismatch" in output.lower()

        print("Outdated revision rejected: PASS")

        print("\n=== UPGRADE TO 0002 ===")

        print(run_command(
            ["-m", "alembic", "upgrade", "head"],
            env,
        ))

        verify_database(
            database,
            "0002",
            expected_snapshot,
            True,
        )

        print("\n=== ORM SCHEMA CONSISTENCY ===")

        print(run_command(
            ["-m", "alembic", "check"],
            env,
        ))

        print("ORM schema consistency: PASS")

        run_command(startup_command, env)

        print("Migrated database startup: PASS")

        print("\n=== SCORING PERSISTENCE TESTS ===")

        run_scoring_tests(database)

        verify_database(
            database,
            "0002",
            expected_snapshot,
            True,
        )

        print("\n=== INVALID REVISION PROTECTION ===")

        with sqlite3.connect(database) as connection:

            connection.execute("""
                UPDATE alembic_version
                SET version_num = 'invalid_revision'
            """)

        output = run_command(
            startup_command,
            env,
            expected_success=False,
        )

        assert "migration mismatch" in output.lower()

        print("Invalid revision rejected: PASS")

        with sqlite3.connect(database) as connection:

            connection.execute("""
                UPDATE alembic_version
                SET version_num = '0002'
            """)

        print("\n=== DOWNGRADE TO 0001 ===")

        print(run_command(
            ["-m", "alembic", "downgrade", "0001"],
            env,
        ))

        verify_database(
            database,
            "0001",
            expected_snapshot,
            False,
        )

        print("\n=== RE-UPGRADE TO 0002 ===")

        print(run_command(
            ["-m", "alembic", "upgrade", "head"],
            env,
        ))

        verify_database(
            database,
            "0002",
            expected_snapshot,
            True,
        )

        print(run_command(
            ["-m", "alembic", "check"],
            env,
        ))

        run_command(startup_command, env)

        print("Re-upgrade startup: PASS")

        print("\n=== MISSING TABLE PROTECTION ===")

        with sqlite3.connect(database) as connection:

            connection.execute(
                "DROP TABLE clip_scores"
            )

        output = run_command(
            startup_command,
            env,
            expected_success=False,
        )

        assert "schema is incomplete" in output.lower()

        print("Missing scoring table rejected: PASS")

    assert checksum(BACKUP) == EXPECTED_CHECKSUM

    print("\n=== FINAL VALIDATION ===")
    print("Backup unchanged: PASS")
    print("Existing records: 39/39 preserved")
    print("Upgrade: PASS")
    print("Downgrade: PASS")
    print("Re-upgrade: PASS")
    print("ORM consistency: PASS")
    print("Startup protection: 5/5 PASS")
    print("Scoring persistence: PASS")
    print("Application database: NOT MODIFIED")
    print("\nIsolated scoring migration: PASSED")


def run_scoring_tests(database):

    from sqlalchemy import (
        create_engine,
        event,
        select,
        func,
    )

    from sqlalchemy.orm import Session
    from sqlalchemy.exc import IntegrityError

    from app.models import (
        Workspace,
        Candidate,
        ClipAsset,
        ScoringPolicy,
        ClipScore,
    )

    engine = create_engine(
        f"sqlite:///{database}"
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, record):

        cursor = connection.cursor()

        cursor.execute("PRAGMA foreign_keys=ON")

        cursor.close()

    try:

        with Session(engine) as db:

            workspace = db.scalars(
                select(Workspace)
            ).first()

            clip = db.scalars(
                select(ClipAsset)
            ).first()

            assert workspace is not None
            assert clip is not None

            candidate = db.get(
                Candidate,
                clip.candidate_id,
            )

            assert candidate is not None

            policy = ScoringPolicy(
                workspace_id=workspace.id,
            )

            db.add(policy)
            db.commit()

            policy_id = policy.id
            candidate_id = candidate.id
            clip_id = clip.id

            print("Scoring policy insertion: PASS")

            preliminary = ClipScore(
                candidate_id=candidate_id,
                policy_id=policy_id,
                scoring_stage="preliminary",
                engagement_score=88,
                hook_score=90,
                eligibility_status="insufficient_evidence",
                blockers=["Missing trend evidence"],
                evidence={
                    "engagement": {
                        "source": "test_fixture",
                        "score": 88,
                    }
                },
                policy_snapshot={
                    "weights": policy.weights,
                    "thresholds": policy.thresholds,
                },
                model_name="test-fixture",
            )

            db.add(preliminary)
            db.commit()

            assert preliminary.clip_asset_id is None
            assert preliminary.trending_score is None
            assert preliminary.overall_score is None

            print("Preliminary score insertion: PASS")
            print("Missing evidence remains nullable: PASS")

            final_score = ClipScore(
                candidate_id=candidate_id,
                clip_asset_id=clip_id,
                policy_id=policy_id,
                scoring_stage="final",
                engagement_score=90,
                virality_score=85,
                trending_score=80,
                views_score=82,
                retention_score=85,
                hook_score=95,
                audience_relevance_score=85,
                uniqueness_score=90,
                overall_score=86.55,
                confidence_score=85,
                eligibility_status="eligible",
                evidence={
                    "source": "synthetic_test_fixture"
                },
                policy_snapshot={
                    "weights": policy.weights,
                    "thresholds": policy.thresholds,
                },
                model_name="test-fixture",
            )

            db.add(final_score)
            db.commit()

            assert final_score.clip_asset_id == clip_id

            assert final_score.eligibility_status == (
                "eligible"
            )

            print("Final score insertion: PASS")

            def expect_rejection(label, obj):

                db.add(obj)

                try:

                    db.commit()

                except IntegrityError:

                    db.rollback()

                    print(f"{label}: PASS")

                else:

                    raise AssertionError(
                        f"{label}: invalid data accepted"
                    )

            def make_score(**overrides):

                values = {
                    "candidate_id": candidate_id,
                    "policy_id": policy_id,
                    "scoring_stage": "preliminary",
                    "eligibility_status": "pending",
                }

                values.update(overrides)

                return ClipScore(**values)

            expect_rejection(
                "Score above 100 rejected",
                make_score(virality_score=101),
            )

            expect_rejection(
                "Negative score rejected",
                make_score(hook_score=-1),
            )

            expect_rejection(
                "Invalid scoring stage rejected",
                make_score(scoring_stage="invalid"),
            )

            expect_rejection(
                "Final score without clip rejected",
                make_score(scoring_stage="final"),
            )

            expect_rejection(
                "Preliminary score with clip rejected",
                make_score(clip_asset_id=clip_id),
            )

            expect_rejection(
                "Invalid eligibility rejected",
                make_score(
                    eligibility_status="invalid"
                ),
            )

            expect_rejection(
                "Eligible score without required values rejected",
                make_score(
                    eligibility_status="eligible"
                ),
            )

            expect_rejection(
                "Unknown candidate rejected",
                make_score(
                    candidate_id="missing-candidate"
                ),
            )

            expect_rejection(
                "Unknown policy rejected",
                make_score(
                    policy_id="missing-policy"
                ),
            )

            expect_rejection(
                "Duplicate active policy rejected",
                ScoringPolicy(
                    workspace_id=workspace.id,
                    version=2,
                    is_active=True,
                ),
            )

            count = db.scalar(
                select(func.count())
                .select_from(ClipScore)
            )

            assert count == 2

            print("Score history preserved: PASS")
            print("Failed insert rollback: PASS")

    finally:

        engine.dispose()


if __name__ == "__main__":

    main()
