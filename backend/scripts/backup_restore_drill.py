"""Coordinated read-only SQLite online backup + storage SHA-256 restore drill.

Writes strictly into a disposable target directory and never modifies the source
database or storage files.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _expected_alembic_head() -> str:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"Expected single Alembic head, found: {heads}")
    return heads[0]


def run_drill(
    source_db: Path,
    source_storage: Path,
    *,
    expected_revision: str | None = None,
) -> dict:
    source_db = source_db.resolve()
    source_storage = source_storage.resolve()
    if not source_db.is_file():
        raise FileNotFoundError(f"Database not found: {source_db}")

    expected_rev = expected_revision or _expected_alembic_head()

    with tempfile.TemporaryDirectory(prefix="clipflow-restore-drill-") as tmp:
        dest = Path(tmp)
        restored_db = dest / "clipflow_restored.sqlite3"
        restored_storage = dest / "storage"

        # 1. Online SQLite backup (safe with active readers)
        src_conn = sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(str(restored_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # 2. Verify restored DB integrity, foreign keys, revision, and row counts
        verify_conn = sqlite3.connect(str(restored_db))
        try:
            verify_conn.execute("PRAGMA foreign_keys = ON")
            integrity = [r[0] for r in verify_conn.execute("PRAGMA integrity_check").fetchall()]
            fk_violations = verify_conn.execute("PRAGMA foreign_key_check").fetchall()
            rev_row = verify_conn.execute("SELECT version_num FROM alembic_version").fetchone()
            restored_rev = rev_row[0] if rev_row else None
            tables = [
                r[0]
                for r in verify_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            ]
            row_counts = {
                t: verify_conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for t in tables
            }
        finally:
            verify_conn.close()

        # 3. Copy & SHA-256 verify media/artifact files (excluding database_backups)
        checked_files = 0
        mismatches = 0
        total_bytes = 0
        if source_storage.is_dir():
            for item in sorted(source_storage.rglob("*")):
                if not item.is_file() or item.is_symlink():
                    continue
                rel = item.relative_to(source_storage)
                if rel.parts and rel.parts[0] == "database_backups":
                    continue
                target = restored_storage / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
                src_hash = _sha256(item)
                dst_hash = _sha256(target)
                checked_files += 1
                total_bytes += target.stat().st_size
                if src_hash != dst_hash:
                    mismatches += 1

        passed = (
            integrity == ["ok"]
            and len(fk_violations) == 0
            and restored_rev == expected_rev
            and mismatches == 0
        )
        return {
            "passed": passed,
            "integrity_check": integrity,
            "foreign_key_violations": len(fk_violations),
            "alembic_revision": restored_rev,
            "expected_revision": expected_rev,
            "table_count": len(tables),
            "row_counts": row_counts,
            "storage_files_verified": checked_files,
            "storage_checksum_mismatches": mismatches,
            "storage_bytes_verified": total_bytes,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=BACKEND_DIR / "clipflow.db")
    parser.add_argument("--storage", type=Path, default=BACKEND_DIR / "storage")
    args = parser.parse_args()
    report = run_drill(args.db, args.storage)
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
