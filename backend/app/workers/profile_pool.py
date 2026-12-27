"""Bounded, profile-scoped admission for independent background passes."""
from concurrent.futures import ThreadPoolExecutor

from app.models import Workspace, ContentProfile
from app.services.profile_context import use_profile


def add_concurrency_argument(parser):
    parser.add_argument("--concurrency", type=int, choices=range(1, 5), default=1,
                        help="Maximum simultaneous profiles (default 1)")


def run_profiles(factory, workspaces, run_cycle, concurrency=1):
    """Recheck admission when a slot becomes free, including after a long wait."""
    if type(concurrency) is not int or not 1 <= concurrency <= 4:
        raise ValueError("Concurrency must be 1–4")
    workspaces = list(dict.fromkeys(workspaces))

    def run(workspace):
        with factory() as db:
            profile = db.get(ContentProfile, workspace)
            if profile and profile.status != "active":
                return {"status": profile.status}
            owner = db.get(Workspace, workspace)
            if owner is None:
                return {"status": "missing"}
            slug = owner.slug
        with use_profile(slug):
            return run_cycle(workspace)

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {ws: pool.submit(run, ws) for ws in workspaces}
        results = {}
        for ws, future in futures.items():
            try:
                results[ws] = future.result()
            except Exception as exc:
                # Provider exception messages can contain credentials.
                results[ws] = {"status": "error", "error": type(exc).__name__}
        return results
