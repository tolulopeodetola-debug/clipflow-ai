import unittest

from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.db.session import get_db

from app.services.scoring_read_service import (
    ScoringReadError,
    ScoringReadNotFoundError,
    ScoringReadConsistencyError,
)


MODULE = "app.api.clip_library"


class ScoringAPITests(unittest.TestCase):

    def setUp(self):

        self.db = MagicMock()

        self.workspace_id = str(uuid4())
        self.clip_id = str(uuid4())
        self.candidate_id = str(uuid4())

        self.workspace = MagicMock()
        self.workspace.id = self.workspace_id

        self.db.scalars.return_value.one_or_none.return_value = (
            self.workspace
        )

        self.previous_overrides = dict(
            app.dependency_overrides
        )

        app.dependency_overrides[get_db] = (
            lambda: self.db
        )

        self.addCleanup(
            self.restore_dependencies
        )

        self.client = TestClient(
            app,
            raise_server_exceptions=False,
        )

        self.addCleanup(self.client.close)

        patcher = patch(
            f"{MODULE}.get_clip_scoring"
        )

        self.reader = patcher.start()

        self.addCleanup(patcher.stop)

        self.reader.return_value = (
            self.make_payload("not_scored")
        )

    def restore_dependencies(self):

        app.dependency_overrides.clear()

        app.dependency_overrides.update(
            self.previous_overrides
        )

    def make_payload(self, status):

        return {
            "schema_version": "1.0",
            "clip_asset_id": self.clip_id,
            "candidate_id": self.candidate_id,
            "scoring_status": status,
            "quality_status": "passed",
            "review_status": "pending_review",
            "preliminary": None,
            "final": None,
        }

    def request(self, clip_id=None, **kwargs):

        return self.client.get(
            f"/api/v1/clips/"
            f"{clip_id or self.clip_id}/scoring",
            **kwargs,
        )

    def test_legacy_clip_returns_200(self):

        response = self.request()

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.json()["scoring_status"],
            "not_scored",
        )

        self.assertIsNone(
            response.json()["preliminary"]
        )

        self.assertIsNone(
            response.json()["final"]
        )

    def test_final_assessment_response(self):

        payload = self.make_payload(
            "final_available"
        )

        payload["preliminary"] = {
            "scoring_stage": "preliminary",
        }

        payload["final"] = {
            "scoring_stage": "final",
            "overall_score": None,
            "confidence_score": None,
            "eligibility_status": "blocked",
            "evidence_coverage": 60.0,
        }

        self.reader.return_value = payload

        response = self.request()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), payload)

    def test_preliminary_only_response(self):

        payload = self.make_payload(
            "preliminary_only"
        )

        payload["preliminary"] = {
            "scoring_stage": "preliminary",
        }

        self.reader.return_value = payload

        response = self.request()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), payload)

    def test_server_resolves_workspace(self):

        response = self.request()

        self.assertEqual(response.status_code, 200)

        self.reader.assert_called_once_with(
            self.db,
            clip_asset_id=self.clip_id,
            workspace_id=self.workspace_id,
        )

    def test_client_cannot_override_workspace(self):

        response = self.request(
            params={
                "workspace_id": str(uuid4()),
            },
        )

        self.assertEqual(response.status_code, 200)

        self.reader.assert_called_once_with(
            self.db,
            clip_asset_id=self.clip_id,
            workspace_id=self.workspace_id,
        )

    def test_workspace_header_not_trusted(self):

        response = self.request(
            headers={
                "X-Workspace-ID": str(uuid4()),
            },
        )

        self.assertEqual(response.status_code, 200)

        self.reader.assert_called_once_with(
            self.db,
            clip_asset_id=self.clip_id,
            workspace_id=self.workspace_id,
        )

    def test_invalid_identifier_returns_400(self):

        response = self.request("invalid")

        self.assertEqual(response.status_code, 400)

        self.reader.assert_not_called()

        self.db.scalars.assert_not_called()

    def test_uuid_normalization(self):

        response = self.request(
            self.clip_id.upper()
        )

        self.assertEqual(response.status_code, 200)

        self.reader.assert_called_once_with(
            self.db,
            clip_asset_id=self.clip_id,
            workspace_id=self.workspace_id,
        )

    def test_unknown_clip_returns_404(self):

        self.reader.side_effect = (
            ScoringReadNotFoundError(
                "Internal record identifier."
            )
        )

        response = self.request()

        self.assertEqual(response.status_code, 404)

        self.assertEqual(
            response.json(),
            {"detail": "Clip not found."},
        )

    def test_outside_workspace_returns_404(self):

        self.reader.side_effect = (
            ScoringReadNotFoundError(
                "Workspace mismatch."
            )
        )

        response = self.request()

        self.assertEqual(response.status_code, 404)

        self.assertEqual(
            response.json(),
            {"detail": "Clip not found."},
        )

    def test_missing_default_workspace(self):

        self.db.scalars.return_value.one_or_none.return_value = (
            None
        )

        response = self.request()

        self.assertEqual(response.status_code, 404)

        self.reader.assert_not_called()

        self.db.add.assert_not_called()
        self.db.commit.assert_not_called()

    def test_consistency_error_is_sanitized(self):

        self.reader.side_effect = (
            ScoringReadConsistencyError(
                "Sensitive internal policy data."
            )
        )

        response = self.request()

        self.assertEqual(response.status_code, 500)

        self.assertEqual(
            response.json(),
            {
                "detail":
                "Scoring assessment is unavailable."
            },
        )

        self.assertNotIn(
            "Sensitive internal",
            response.text,
        )

    def test_generic_read_error_is_sanitized(self):

        self.reader.side_effect = ScoringReadError(
            "Internal service failure."
        )

        response = self.request()

        self.assertEqual(response.status_code, 500)

        self.assertNotIn(
            "Internal service failure",
            response.text,
        )

    def test_cache_control(self):

        response = self.request()

        self.assertEqual(
            response.headers.get("Cache-Control"),
            "no-store",
        )

    def test_endpoint_does_not_write(self):

        response = self.request()

        self.assertEqual(response.status_code, 200)

        for operation in (
            "add",
            "add_all",
            "delete",
            "flush",
            "commit",
            "execute",
        ):

            with self.subTest(operation=operation):

                getattr(
                    self.db,
                    operation,
                ).assert_not_called()

    def test_post_not_allowed(self):

        response = self.client.post(
            f"/api/v1/clips/"
            f"{self.clip_id}/scoring"
        )

        self.assertEqual(response.status_code, 405)

        self.reader.assert_not_called()

    def test_openapi_registration(self):

        response = self.client.get(
            "/openapi.json"
        )

        self.assertEqual(response.status_code, 200)

        paths = response.json()["paths"]

        self.assertIn(
            "/api/v1/clips/{clip_id}/scoring",
            paths,
        )

        self.assertIn(
            "get",
            paths[
                "/api/v1/clips/{clip_id}/scoring"
            ],
        )


if __name__ == "__main__":
    unittest.main()
