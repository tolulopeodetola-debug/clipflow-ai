"""Manage only local processes started by this API. Never signal a heartbeat PID."""
import atexit
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

from app.db.session import BACKEND_DIR, DATABASE_URL


def child_environment():
    env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR", "LANG") if key in os.environ}
    env.update(DATABASE_URL=DATABASE_URL, PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1",
               CLIPFLOW_AI_PROVIDER="ollama", CLIPFLOW_TRANSCRIPTION_PROVIDER="local",
               GLOBAL_DRY_RUN="true", CLIPFLOW_LIVE_PUBLISHING_ENABLED="0",
               CLIPFLOW_OFFLINE_SUPERVISOR="1", CLIPFLOW_ADAPTIVE_SLOTS="1")
    return env


class ManagedWorker:
    def __init__(self, module):
        self.module = module
        self.lock = threading.RLock()
        self.child = None
        self.status = "unmanaged"
        self.slots = 1
        self.restarts = 0
        self.generation = 0
        self.last_exit = None

    def snapshot(self):
        with self.lock:
            return dict(status=self.status, slots=self.slots, restarts=self.restarts,
                        last_exit=self.last_exit)

    def _launch(self):
        try:
            self.child = subprocess.Popen(
                [sys.executable, "-m", self.module, "--concurrency", str(self.slots)],
                cwd=BACKEND_DIR, env=child_environment(), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            self.status = "failed"
            raise
        self.status = "running"
        threading.Thread(target=self._watch, args=(self.child,), daemon=True).start()

    def _watch(self, process):
        code = process.wait()
        with self.lock:
            if process is not self.child:
                return
            self.child = None
            if isinstance(code, int) and code and self.status not in {"stopping", "restarting"}:
                self.last_exit = code
            if self.status == "stopping":
                self.status = "stopped"
            elif self.status == "restarting":
                self._launch()
            elif code and self.restarts < 2:
                self.restarts += 1
                self.status = "recovering"
                generation = self.generation
                timer = threading.Timer(5*self.restarts, self._recover, args=(generation,))
                timer.daemon = True
                timer.start()
            else:
                self.status = "failed" if code else "stopped"

    def _recover(self, generation):
        with self.lock:
            if self.generation == generation and self.status == "recovering":
                self._launch()

    def control(self, action, slots=1):
        if type(slots) is not int or slots not in range(1, 5):
            raise ValueError("Choose one to four slots.")
        with self.lock:
            if action == "start":
                if self.child or self.status == "recovering":
                    raise ValueError("Worker is already managed.")
                self.last_exit = None
                self.restarts, self.slots = 0, slots
                self._launch()
            elif action in {"stop", "restart"}:
                if action == "restart" and self.status != "running":
                    raise ValueError("Only an API-managed running worker can restart.")
                self.generation += 1
                if self.child is None:
                    self.status = "stopped"
                else:
                    if action == "restart":
                        self.slots, self.restarts = slots, 0
                    prior = self.status
                    self.status = "stopping" if action == "stop" else "restarting"
                    if prior == "running":
                        self.child.terminate()
            else:
                raise ValueError("Unknown action.")
            return self.snapshot()


workers = {"processing": ManagedWorker("app.workers.processing_worker"),
           "supervisor": ManagedWorker("app.workers.supervisor")}


@atexit.register
def shutdown():
    for worker in workers.values():
        worker.control("stop")


def available_slots(limit, resources):
    """Back off on pressure without terminating any in-flight jobs."""
    if resources["disk_free"] < 2 * 1024**3:
        return 0
    if (resources["disk_free"] < 5 * 1024**3
            or (resources["memory_used_pct"] or 0) >= 90
            or resources["load_one_minute"] > (resources["cpu_count"] or 1)):
        return min(1, limit)
    return limit


def host_resources():
    disk = shutil.disk_usage(BACKEND_DIR)
    memory = None
    try:
        if sys.platform == "darwin":
            total = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2))
            output = subprocess.check_output(["/usr/bin/vm_stat"], timeout=2, text=True)
            pages = {k: int(v.strip().rstrip(".")) for line in output.splitlines()[1:] if ":" in line
                     for k,v in [line.split(":", 1)] if v.strip().rstrip(".").isdigit()}
            free = (pages["Pages free"] + pages["Pages inactive"]) * os.sysconf("SC_PAGE_SIZE")
            memory = round(100*(1-free/total))
        elif sys.platform.startswith("linux"):
            info = {r.split(":")[0]: int(r.split()[1]) for r in Path("/proc/meminfo").read_text().splitlines()}
            memory = round(100*(1-info["MemAvailable"]/info["MemTotal"]))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return dict(cpu_count=os.cpu_count(), load_one_minute=round(os.getloadavg()[0], 2),
                memory_used_pct=memory, disk_free=disk.free, disk_total=disk.total)
