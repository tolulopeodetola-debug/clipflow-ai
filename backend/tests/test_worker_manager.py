import os
import unittest
from unittest.mock import patch, Mock

from app.services.worker_manager import child_environment, ManagedWorker


class WorkerControlTests(unittest.TestCase):
    def test_local_only_environment(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "dummy", "CLIPFLOW_LIVE_PUBLISHING_ENABLED": "1"}):
            env = child_environment()
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(env["CLIPFLOW_LIVE_PUBLISHING_ENABLED"], "0")
        self.assertEqual(env["CLIPFLOW_AI_PROVIDER"], "ollama")
        for key in ("PYTHON_DOTENV_DISABLED", "HF_HUB_OFFLINE", "CLIPFLOW_OFFLINE_SUPERVISOR"):
            self.assertEqual(env[key], "1")

    def test_stop_restart_and_bounded_recovery(self):
        worker = ManagedWorker("app.workers.processing_worker")
        with patch("app.services.worker_manager.subprocess.Popen", side_effect=lambda *a, **k: Mock()) as spawn, \
                patch("threading.Thread.start"):
            with self.assertRaises(ValueError):
                worker.control("restart")
            worker.control("start", 2)
            self.assertEqual(spawn.call_args.args[0][-1], "2")
            with self.assertRaises(ValueError):
                worker.control("start")
            worker.control("restart", 3)
            worker.child.terminate.assert_called_once()
            worker._watch(worker.child)
            self.assertEqual(spawn.call_count, 2)
            for _ in range(2):
                worker.child.wait.return_value = 1
                worker._watch(worker.child)
                self.assertEqual(worker.status, "recovering")
                worker._recover(worker.generation)
            worker.child.wait.return_value = 1
            worker._watch(worker.child)
            self.assertEqual(worker.status, "failed")
            self.assertEqual(spawn.call_count, 4)
            worker.control("stop")
            self.assertEqual(worker.status, "stopped")
