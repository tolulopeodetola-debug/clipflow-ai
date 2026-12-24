import argparse
import json

from sqlalchemy import select

from app.db.session import SessionLocal
from app.db.init_db import init_db

from app.models import ProcessingJob

from app.services.processing_job_service import (
    begin_queue_transaction,
)

from app.services.clip_persistence_service import (
    load_processing_result,
    persist_processing_result,
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--dry-run",
        action="store_true",
    )

    parser.add_argument(
        "--job-id",
        default=None,
    )

    args = parser.parse_args()

    init_db()

    totals = {
        "jobs_processed": 0,
        "candidates_created": 0,
        "candidates_existing": 0,
        "clips_created": 0,
        "clips_existing": 0,
        "clips_without_assets": 0,
    }

    with SessionLocal() as db:

        try:

            begin_queue_transaction(db)

            query = select(ProcessingJob).where(
                ProcessingJob.status == "completed"
            )

            if args.job_id:

                query = query.where(
                    ProcessingJob.id == args.job_id
                )

            jobs = db.scalars(query).all()

            if args.job_id and not jobs:
                raise ValueError(
                    "Completed job not found."
                )

            for job in jobs:

                print("\nProcessing job:", job.id)

                result = load_processing_result(job)

                summary = persist_processing_result(
                    db,
                    job,
                    result,
                )

                print(json.dumps(summary, indent=2))

                totals["jobs_processed"] += 1

                for key, value in summary.items():
                    totals[key] += value

            if args.dry_run:

                db.rollback()

                print("\nDRY RUN: No records committed.")

            else:

                db.commit()

                print("\nDatabase import committed.")

        except Exception:

            db.rollback()

            raise

    print("\n=== IMPORT SUMMARY ===")

    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()
