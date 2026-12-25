"""Host-local pause flags shared across workers for the single-owner installation."""
from pathlib import Path

from app.services.test_crowd_personas import PLATFORM_PERSONAS

ROOT = Path(__file__).resolve().parents[2] / "storage" / "worker_controls"
TARGETS = ("publishing", "generation", "panels", "feedback", *PLATFORM_PERSONAS)


def flag(target):
    if target not in TARGETS or ROOT.is_symlink() or ROOT.parent.is_symlink():
        raise ValueError("Invalid worker control.")
    return ROOT / (target.replace(" ", "_") + ".paused")


def paused(target):
    path = flag(target)
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def set_paused(target, value):
    path = flag(target)
    if value:
        ROOT.mkdir(parents=True, exist_ok=True)
        try:
            path.touch(exist_ok=False)
        except FileExistsError:
            pass
    elif paused(target):
        if path.is_symlink() or not path.is_file() or path.stat().st_size:
            raise ValueError("Unexpected pause flag. Inspect locally.")
        path.unlink(missing_ok=True)


def publishing_paused(platform):
    return paused("publishing") or paused(platform)
