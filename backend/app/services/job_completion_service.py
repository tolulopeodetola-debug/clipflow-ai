import logging

from fastapi import HTTPException

from app.db.session import SessionLocal
from app.models import ProcessingJob

from app.services.processing_job_service import (
    normalize_id,
    begin_queue_transaction,
    serialize_job,
    utc_now,
)

from app.services.clip_persistence_service import (
    load_processing_result,
    persist_processing_result,
)


from app.services.job_scoring_persistence import (
    persist_job_scores,
)


logger = logging.getLogger(__name__)


def complete_job_with_assets(job_id: str) -> dict:

    job_id = normalize_id(job_id)

    with SessionLocal() as db:

        try:

            begin_queue_transaction(db)

            job = db.get(
                ProcessingJob,
                job_id,
            )

            if job is None:

                raise HTTPException(
                    status_code=404,
                    detail="Processing job not found.",
                )

            if job.status != "running":

                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Only running jobs can "
                        "be completed."
                    ),
                )

            result = load_processing_result(job)

            persistence_summary = (
                persist_processing_result(
                    db,
                    job,
                    result,
                )
            )

            scoring_summary = persist_job_scores(
                db,
                job,
                result,
            )

            persistence_summary.update(
                scoring_summary
            )

            now = utc_now()

            job.status = "completed"
            job.current_stage = "completed"
            job.progress = 100
            job.finished_at = now
            job.updated_at = now
            job.error_message = None

            db.flush()

            response = serialize_job(job)

            db.commit()

        except Exception:

            db.rollback()

            raise

    logger.info(
        "Job %s completed with persisted assets: %s",
        job_id,
        persistence_summary,
    )

    return response
