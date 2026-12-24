from datetime import datetime, timedelta, timezone
import unittest
from uuid import uuid4

import test_operator
from app.models import Video, SourceObservation
from app.services.source_observations import evidence, references_current


class ObservationTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.url = f"http://testserver/api/v1/sources/{self.video_id}/observations"
        self.video = self.db.get(Video, self.video_id)
        now = datetime.now(timezone.utc)
        self.body = dict(kind="trend_data", citation="Report 42", description="Example aggregate data",
                         expected_version=0, confirmed=True,
                         observed_at=(now-timedelta(hours=1)).isoformat(),
                         expires_at=(now+timedelta(days=1)).isoformat())

    def post(self, **changes):
        return self.api.post(self.url, json={**self.body, **changes})

    def test_all_dimensions_and_reference_isolation(self):
        for kind in ("trend_data","historical_analytics","audience_profile"):
            self.assertEqual(self.post(kind=kind).status_code, 200)
        records = evidence(self.db, self.video)
        self.assertEqual(len(records), 3)
        self.assertNotIn("Report 42", str(records))
        self.assertEqual(self.api.get(self.url.replace(self.video_id,str(uuid4()))).status_code,404)
        self.assertEqual(self.post(kind="duplicate_analysis").status_code,422)

    def test_invalid_inputs(self):
        for changes in (dict(confirmed=False),dict(confirmed="true"),dict(citation="https://example.test"),
                        dict(description="Bearer private value"),dict(observed_at=self.body["expires_at"]),
                        dict(expires_at=self.body["observed_at"]),dict(expires_at="2099-01-01T00:00:00Z"),
                        dict(observed_at="2026-01-01T00:00:00"),dict(extra=True)):
            self.assertEqual(self.post(**changes).status_code,422)
        self.assertFalse(evidence(self.db,self.video))

    def test_supersession_withdrawal_and_expiry(self):
        first = self.post().json()
        payload = {"observation_references":["observation:"+first["id"]]}
        self.assertTrue(references_current(self.db,self.video,payload))
        future = datetime.now(timezone.utc) + timedelta(days=2)
        self.assertFalse(references_current(self.db,self.video,payload,future))
        self.assertEqual(self.post().status_code,409)
        second = self.post(expected_version=1).json()
        self.assertFalse(references_current(self.db,self.video,payload))
        row = self.db.get(SourceObservation,second["id"])
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.db.commit()
        self.assertFalse(evidence(self.db,self.video))
        self.assertEqual(self.api.put(self.url+"/"+second["id"]+"/withdraw").status_code,200)
        self.assertEqual(self.post(expected_version=2).status_code,409)
        self.assertFalse(self.api.get(self.url).json()["rows"][0]["active"])
