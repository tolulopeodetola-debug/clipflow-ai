import unittest
from uuid import uuid4

import test_operator
from app.models import Destination
from scripts.youtube_account import binding
from app.services.youtube_auth import YouTubeError
from app.services.youtube_metrics import verified_video


class YouTubeBindingTests(unittest.TestCase):
    setUp = test_operator.OperatorTests.setUp

    def test_only_selected_workspace_youtube_profiles(self):
        from app.api.operator import owner
        channel = "UC"+"a"*22
        for platform in ("YouTube Shorts", "X"):
            row = Destination(workspace_id=owner(self.db),platform=platform,handle="example",
                              timezone_name="UTC",daily_limit=1,spacing_minutes=60)
            self.db.add(row)
            self.db.flush()
            if platform=="X":
                with self.assertRaises(YouTubeError):
                    binding(self.db,row.id,channel)
            else:
                target = binding(self.db,row.id,channel)
                self.assertEqual(target.handle,"example")
                with self.assertRaises(YouTubeError):
                    verified_video(self.db,target,uuid4())
        with self.assertRaises(YouTubeError):
            binding(self.db,uuid4(),channel)
