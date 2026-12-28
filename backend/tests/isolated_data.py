"""Build migrated, synthetic SQLite templates once per test process."""
import atexit
import shutil
import subprocess
import sys
import tempfile
from functools import cache
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Candidate, ClipAsset, ProcessingJob, ScoringPolicy, Video, Workspace
from app.services.scoring_contracts import SCORING_DIMENSIONS
from app.services.scoring_persistence_service import persist_scoring_result
from app.services.scoring_policy_service import get_policy_configuration
from app.services import autopilot_media_validation as media
import test_scoring_engine

ROOT = Path(__file__).resolve().parents[1]
_temp = tempfile.TemporaryDirectory()
atexit.register(_temp.cleanup)


def seed(db, directory):
    def add(row):
        db.add(row)
        db.flush()
        return row

    ws = add(Workspace(name="Test", slug="test"))
    policy = add(ScoringPolicy(workspace_id=ws.id))
    video = add(Video(workspace_id=ws.id, original_filename="test.mp4",
                      stored_filename="test.mp4", file_size_bytes=100))
    job = add(ProcessingJob(video_id=video.id, status="completed", attempt_count=1))
    scoring = test_scoring_engine.ScoringEngineTests()
    scoring.setUp()
    scoring.configuration = get_policy_configuration(policy)
    for index in range(2):
        candidate = add(Candidate(processing_job_id=job.id, attempt_number=1,
                                  source_candidate_id=f"{video.id}_{index}",
                                  start_seconds=10, end_seconds=55, title="Test clip",
                                  engagement_score=90))
        relative = Path("storage/processing_results") / job.id / "attempt_1/assets" / f"{index}.mp4"
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        # Distinct equal-length files. Duplicate tests explicitly reuse the same bytes.
        path.write_bytes(f"synthetic-media-{index}".encode())
        clip = add(ClipAsset(candidate_id=candidate.id, title=candidate.title,
                             clip_path=str(relative), file_size_bytes=path.stat().st_size,
                             duration_seconds=45, quality_status="passed"))
        if index:
            continue  # Legacy clip without assessments.
        for original in (scoring.preliminary, scoring.final):
            data = original.model_copy(update=dict(
                workspace_id=ws.id, source_candidate_id=candidate.source_candidate_id,
                title=candidate.title, clip_asset_id=clip.id if original is scoring.final else None))
            result = scoring.run_scoring(data, missing=SCORING_DIMENSIONS)
            score = persist_scoring_result(db, scoring_input=data, result=result,
                                   candidate_id=candidate.id, policy_id=policy.id,
                                   processing_job_id=job.id, attempt_number=1)
            if original is scoring.final:
                score.blockers = ["missing_test_evidence"]
    db.commit()


@cache
def template(revision):
    directory = Path(_temp.name) / revision
    directory.mkdir(exist_ok=True)
    database = directory / "fixture.sqlite3"
    url = f"sqlite:///{database}"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision],
                   cwd=ROOT, env={"DATABASE_URL": url, "HOME": str(directory)},
                   check=True, stdout=subprocess.DEVNULL)
    engine = create_engine(url)
    try:
        with Session(engine) as db:
            seed(db, directory)
    finally:
        engine.dispose()
    return database


def copy_fixture(case, destination, revision="0008"):
    source = template(revision)
    shutil.copyfile(source, destination)
    case.enterContext(patch.multiple(media, BACKEND_DIR=source.parent,
                                     RESULTS_DIR=source.parent / "storage/processing_results"))


def scoring_session(case):
    directory = case.enterContext(tempfile.TemporaryDirectory())
    path = Path(directory) / "scores.sqlite3"
    shutil.copyfile(template("head"), path)
    engine = create_engine(f"sqlite:///{path}")
    case.addCleanup(engine.dispose)
    return case.enterContext(Session(engine))


def seed_panel(db, workspace, clip, path, platform):
    """Independent synthetic votes for delivery tests. Does not invoke a model."""
    from app.models import PanelSession, PanelVote
    from app.services.local_inference import digest, VISION
    from app.services.test_crowd_personas import PLATFORM_PERSONAS
    panel = PanelSession(workspace_id=workspace,clip_asset_id=clip.id,platform=platform,
        judge_mode="hybrid",vision_model=VISION,media_sha256=digest(path),yes_votes=5,
        approval_pct=100,average_score=80,verdict="nominated",summary="Fixture only")
    db.add(panel)
    db.flush()
    for p in PLATFORM_PERSONAS[platform]:
        db.add(PanelVote(session_id=panel.id,persona_id=p.persona_id,persona_name=p.name,
            persona_role=p.role,vote="nominate",score=80,hook_reaction="Fixture",critique="Fixture"))
    db.flush()
    return panel
