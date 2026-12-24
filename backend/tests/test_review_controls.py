import unittest
import test_operator


class ReviewControls(unittest.TestCase):
    setUp = test_operator.OperatorTests.setUp

    def test_paused_concurrency_and_limits(self):
        self.api.put("policy",json=dict(enabled=False,expected_updated_at=None))
        def policy():
            return self.api.get("autopilot").json()["policy"]
        data = dict(expected_updated_at=policy()["updated_at"],human_review_required=True,
                    adaptive_review_enabled=True,automatic_queue_handoff_enabled=False,
                    exceptional_review_minutes=15,high_review_minutes=45,
                    standard_review_minutes=90,maximum_review_minutes=120)
        for bad in (dict(high_review_minutes=12),dict(maximum_review_minutes=181),
                    dict(bypass_missing_evidence=True),dict(human_review_required=1)):
            self.assertEqual(self.api.put("policy/review",json={**data,**bad}).status_code,422)
        self.assertEqual(self.api.put("policy/review",json=data).status_code,200)
        self.assertEqual(self.api.put("policy/review",json=data).status_code,409)
        current = policy()
        config = current["configuration"]
        self.assertTrue(config["human_review_required"])
        self.assertFalse(config["automatic_approval_enabled"])
        self.assertFalse(config["enabled"])
        self.assertEqual(config["review"]["maximum_review_minutes"],120)
        self.api.put("policy",json=dict(enabled=True,expected_updated_at=current["updated_at"]))
        data["expected_updated_at"] = policy()["updated_at"]
        self.assertEqual(self.api.put("policy/review",json=data).status_code,409)
