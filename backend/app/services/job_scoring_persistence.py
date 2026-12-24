from sqlalchemy import select

from app.models import (
    Candidate,
    ClipAsset,
    ClipScore,
    ScoringPolicy,
    Video,
)

from app.services.scoring_artifact_service import (
    deserialize_pipeline_score,
)

from app.services.scoring_persistence_service import (
    persist_scoring_result,
)


class JobScoringPersistenceError(ValueError):
    """Invalid job scoring artifact."""


def persist_job_scores(db, job, result):

    summary = {
        "preliminary_scores": 0,
        "final_scores": 0,
    }

    stages = (
        "preliminary",
        "final",
    )

    batches = {
        stage: result.get(f"{stage}_scoring")
        for stage in stages
    }

    # Historical processing artifacts.
    if all(
        batch is None
        for batch in batches.values()
    ):

        return summary

    for stage, batch in batches.items():

        if not isinstance(batch, dict):

            raise JobScoringPersistenceError(
                f"Missing or invalid {stage} batch."
            )

        if batch.get("scoring_stage") != stage:

            raise JobScoringPersistenceError(
                "Batch scoring stage mismatch."
            )

        if batch.get("schema_version") != "1.0":

            raise JobScoringPersistenceError(
                "Unsupported scoring batch version."
            )

        if not isinstance(
            batch.get("scores"),
            list,
        ):

            raise JobScoringPersistenceError(
                "Invalid scoring collection."
            )

    preliminary = batches["preliminary"]

    final = batches["final"]

    for name in (
        "policy_id",
        "policy_version",
    ):

        if preliminary.get(name) != final.get(name):

            raise JobScoringPersistenceError(
                "Attempt scoring policy mismatch."
            )

    candidates = db.scalars(
        select(Candidate).where(
            Candidate.processing_job_id == job.id,
            Candidate.attempt_number == job.attempt_count,
        )
    ).all()

    candidate_map = {
        candidate.source_candidate_id: candidate
        for candidate in candidates
    }

    video = db.get(
        Video,
        job.video_id,
    )

    if video is None:

        raise JobScoringPersistenceError(
            "Source video unavailable."
        )

    seen = set()

    for stage in stages:

        batch = batches[stage]

        for payload in batch["scores"]:

            scored = deserialize_pipeline_score(
                payload
            )

            scoring_input = scored.scoring_input

            if scoring_input.scoring_stage.value != stage:

                raise JobScoringPersistenceError(
                    "Score stage mismatch."
                )

            if (
                scored.policy_id != batch.get("policy_id")
                or scored.policy_version
                != batch.get("policy_version")
            ):

                raise JobScoringPersistenceError(
                    "Score policy mismatch."
                )

            policy = db.get(
                ScoringPolicy,
                scored.policy_id,
            )

            if (
                policy is None
                or policy.workspace_id != video.workspace_id
                or policy.version != scored.policy_version
            ):

                raise JobScoringPersistenceError(
                    "Invalid historical scoring policy."
                )

            source_id = scoring_input.source_candidate_id

            candidate = candidate_map.get(
                source_id
            )

            if candidate is None:

                raise JobScoringPersistenceError(
                    "Score references unknown candidate."
                )

            identity = (
                stage,
                source_id,
            )

            if identity in seen:

                raise JobScoringPersistenceError(
                    "Duplicate score in processing artifact."
                )

            seen.add(identity)

            if stage == "final":

                asset = db.get(
                    ClipAsset,
                    scoring_input.clip_asset_id,
                )

                if (
                    asset is None
                    or asset.candidate_id != candidate.id
                ):

                    raise JobScoringPersistenceError(
                        "Final score asset identity mismatch."
                    )

                if asset.quality_status not in {
                    "passed",
                    "passed_with_warnings",
                }:

                    raise JobScoringPersistenceError(
                        "Final score references failed asset."
                    )

                matching_clips = [
                    clip
                    for clip in result["clips"]
                    if clip["candidate_id"] == source_id
                    and clip.get("clip_asset_id") == asset.id
                ]

                if len(matching_clips) != 1:

                    raise JobScoringPersistenceError(
                        "Final score asset missing from artifact."
                    )

            persist_scoring_result(
                db,
                scoring_input=scoring_input,
                result=scored.result,
                candidate_id=candidate.id,
                policy_id=scored.policy_id,
                processing_job_id=job.id,
                attempt_number=job.attempt_count,
            )

            summary[f"{stage}_scores"] += 1

    db.flush()

    return summary
