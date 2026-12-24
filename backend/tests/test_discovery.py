import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from sqlalchemy import select

import test_operator
from app.models import ClipAsset, ProcessingJob, SourceEntry, Video
from app.services.source_registry import register

BASE = "http://testserver/api/v1/"
CHANNEL = "UC" + "x" * 22
KEY = "abcdefghijk"


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.enterContext(patch.dict(os.environ, CLIPFLOW_YOUTUBE_DISCOVERY="1",
                                     YOUTUBE_API_KEY="test-only-key"))
        self.get = self.enterContext(patch("app.services.youtube_discovery.httpx.get"))

    def search(self, **values):
        return self.api.post(BASE + "sources/youtube/search",
                             json={"creator": CHANNEL, "use_quota": True, **values})

    def test_disabled_and_invalid_requests_use_no_quota(self):
        with patch.dict(os.environ, CLIPFLOW_YOUTUBE_DISCOVERY="0"):
            self.assertFalse(self.api.get(BASE + "sources/youtube").json()["configured"])
            self.assertEqual(self.search().status_code, 503)
        for values in [dict(use_quota=False), dict(use_quota="true"),
                       dict(start="2026-12-23", end="2026-12-22"),
                       dict(creator="https://example.com/@foo")]:
            self.assertEqual(self.search(**values).status_code, 422)
        self.get.assert_not_called()

    def test_name_requires_channel_selection(self):
        with patch("app.services.youtube_discovery.request_items", return_value=[
                {"snippet": {"channelId": CHANNEL, "title": "A &amp; B"}}]) as lookup:
            result = self.search(creator="A and B").json()
            self.assertEqual(result["channels"], [{"id": CHANNEL, "title": "A & B"}])
            self.assertEqual(result["videos"], [])
            lookup.assert_called_once()

    def test_handle_and_date_filter_duplicate_and_missing_metrics(self):
        self.api.post(BASE + "sources/links", json={"links": ["https://youtu.be/" + KEY]})
        def item(key, channel=CHANNEL, visibility="public", views=None):
            return {"id": key, "status":{"privacyStatus":visibility},
                    "snippet":{"title":"A &amp; B", "channelTitle":"Creator", "channelId":channel,
                               "publishedAt":"2026-01-03T23:59:59Z"},
                    "statistics":{"viewCount":views}}
        videos = [item(KEY), item("b"*11, views="0"), item("c"*11, visibility="private"),
                  item("d"*11, channel="different")]
        def reply(items):
            return httpx.Response(200, json={"items":items}, request=httpx.Request("GET","https://example.com"))
        self.get.side_effect = [reply([{"id":CHANNEL}]),
                                reply([{"id":{"videoId":v["id"]}} for v in videos]),
                                reply(videos)]
        response = self.search(creator="https://www.youtube.com/@example", start="2026-01-03",
                               end="2026-01-03", order="viewCount")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual([(v["registered"],v["views"]) for v in result["videos"]],
                         [(True,None),(False,0)])
        self.assertFalse(result["publishing_authorized"])
        self.assertNotIn("test-only-key", response.text)
        self.assertEqual(self.get.call_count,3)
        self.assertEqual(self.get.call_args_list[1].kwargs["params"]["publishedBefore"],
                         "2026-01-04T00:00:00Z")
        self.assertEqual(len(self.db.scalars(select(SourceEntry)).all()),1)

    def test_provider_failures_are_redacted(self):
        self.get.side_effect = httpx.TimeoutException("test-only-key")
        response = self.search()
        self.assertEqual(response.status_code,502)
        self.assertNotIn("test-only-key",response.text)
        self.get.side_effect = None
        self.get.return_value = httpx.Response(403)
        self.assertEqual(self.search().status_code,503)

    def test_metrics_counts_and_times(self):
        def metrics():
            return self.api.get(BASE + "operations/analytics").json()
        self.assertEqual(metrics()["unindexed_last_24h"],2)
        self.assertIsNone(metrics()["median_wait_seconds"])
        video = self.db.get(Video,self.video_id)
        register(self.db,video.workspace_id,"test","upload",1,"sha256:"+"a"*64,video=video)
        job = self.db.scalar(select(ProcessingJob))
        now = datetime.now(timezone.utc)
        job.created_at = now - timedelta(seconds=50)
        job.started_at = now - timedelta(seconds=40)
        job.finished_at = now - timedelta(seconds=5)
        self.db.commit()
        result = metrics()
        self.assertEqual(result["reviewable_last_24h"],2)
        self.assertEqual(result["new_segments_last_24h"],1)
        self.assertEqual(result["repeat_renders_last_24h"],1)
        self.assertEqual(result["median_wait_seconds"],10)
        self.assertEqual(result["median_processing_seconds"],35)
        job.attempt_count = 2
        self.db.scalar(select(ClipAsset)).created_at = now - timedelta(days=3)
        self.db.commit()
        result = metrics()
        self.assertEqual(result["new_segments_last_24h"],0)
        self.assertEqual(result["repeat_renders_last_24h"],1)
        self.assertIsNone(result["median_wait_seconds"])

    def test_registry_date_range(self):
        self.api.post(BASE+"sources/links", json={"links":["https://youtu.be/"+KEY]})
        row = self.db.scalar(select(SourceEntry))
        row.created_at = datetime(2025,1,1,23,59,tzinfo=timezone.utc)
        self.db.commit()
        self.assertEqual(self.api.get(BASE+"sources?registered_from=2025-01-01&registered_to=2025-01-01").json()["total"],1)
        self.assertEqual(self.api.get(BASE+"sources?registered_from=2025-01-02").json()["total"],0)
