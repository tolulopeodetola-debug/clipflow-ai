import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db.session import get_db
from app.main import app
from app.models import ClipAutopilot, Video, Workspace
from isolated_data import scoring_session


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.db = scoring_session(self)
        self.db.scalar(select(Workspace)).slug = "default"
        self.video_id = self.db.scalar(select(Video.id))
        self.db.commit()
        factory = sessionmaker(self.db.get_bind())

        def session():
            with factory() as db:
                yield db

        previous = app.dependency_overrides.copy()
        self.addCleanup(setattr, app, "dependency_overrides", previous)
        app.dependency_overrides = {**previous, get_db: session}
        self.api = TestClient(app, base_url="http://testserver/api/v1/operator/")
        self.addCleanup(self.api.close)

    def test_pause_first_and_stale_resume(self):
        self.assertIsNone(self.api.get("autopilot").json()["policy"])
        body = dict(enabled=True, expected_updated_at=None)
        self.assertEqual(self.api.put("policy", json=body).status_code, 409)
        self.assertEqual(self.api.put("policy", json={**body, "enabled": False}).status_code, 200)
        body["expected_updated_at"] = self.api.get("autopilot").json()["policy"]["updated_at"]
        self.assertTrue(self.api.put("policy", json=body).json()["enabled"])
        self.assertFalse(self.api.put("policy", json={**body, "enabled": False}).json()["enabled"])
        self.assertEqual(self.api.put("policy", json=body).status_code, 409)

    def test_dry_run_and_hold(self):
        self.api.put("policy", json=dict(enabled=False, expected_updated_at=None))
        item = self.api.get("autopilot").json()["clips"][0]
        path = f"clips/{item['id']}/"
        report = self.api.get(path + "dry-run").json()
        self.assertFalse(report["publishing_authorized"])
        self.assertFalse(report["handoff"]["ready"])
        self.assertIsNone(self.db.scalar(select(ClipAutopilot)))
        for action in ("hold", "release"):
            response = self.api.post(path + "intervention", json=dict(action=action, reason="Test"))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["human_hold_active"], action == "hold")

    def test_rights_and_revocation(self):
        url = f"videos/{self.video_id}/rights"
        evidence = dict(basis="owned", evidence_reference="Test evidence", verified_by="Owner",
                        expected_id=None, editing_allowed=True, redistribution_allowed=True,
                        commercial_use_allowed=True)
        self.assertFalse(self.api.get(url).json()["content_rights_confirmed"])
        result = self.api.post(url, json=evidence).json()
        self.assertTrue(result["content_rights_confirmed"], result)
        self.assertEqual(self.api.post(url, json=evidence).status_code, 409)
        revoked = self.api.post(url, json=dict(expected_id=result["evidence_id"], reason="Ended"))
        self.assertFalse(revoked.json()["content_rights_confirmed"])
        self.assertEqual(self.api.get(f"videos/{uuid4()}/rights").status_code, 404)

    def test_operations_use_persisted_rows_and_never_write(self):
        for endpoint in ("analytics", "inventory", "refill"):
            result = self.api.get("http://testserver/api/v1/operations/" + endpoint)
            self.assertEqual(result.status_code, 200)
            data = result.json()
            if endpoint == "analytics":
                self.assertEqual(data["quality"]["passed"], 2)
                self.assertIsNone(data["verified_posts"])
                self.assertEqual(data["jobs"], {"completed": 1})
            elif endpoint == "inventory":
                self.assertEqual(data["source_bytes"], 100)
                self.assertFalse(data["deletion_enabled"])
            else:
                self.assertEqual(data["enqueued"], 0)
                self.assertIn("activity_window_unverified", data["blockers"])
