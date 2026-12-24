import hashlib
from pathlib import Path
import tempfile
import unittest

import httpx

from app.services.delivery_journal import DeliveryBlocked
from app.services.meta_delivery import MetaAccount, MetaAdapter, MetaBinding, MetaError, MetaUpload
from test_youtube_delivery import Store


class MetaDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "clip.mp4"
        self.path.write_bytes(b"meta-clip-bytes")
        self.digest = hashlib.sha256(b"meta-clip-bytes").hexdigest()
        self.requests = []
        self.status_override = None

    def _client(self, handler):
        return self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))

    def test_instagram_reels_submit_verify_and_metrics(self):
        def handle(r):
            self.requests.append(r)
            if r.url.path.endswith("/media"):
                return httpx.Response(200, json={"id": "cont_123"})
            if r.url.path.endswith("/media_publish"):
                return httpx.Response(200, json={"id": "ig_post_456"})
            if r.url.path.endswith("/ig_post_456/insights"):
                return httpx.Response(200, json={"data": [
                    {"name": "plays", "values": [{"value": 1200}]},
                    {"name": "likes", "values": [{"value": 85}]},
                    {"name": "comments", "values": [{"value": 9}]},
                ]})
            if r.url.path.endswith("/ig_post_456"):
                return httpx.Response(200, json={"id": "ig_post_456", "media_type": "VIDEO", "permalink": "https://www.instagram.com/reel/abc/"})
            return httpx.Response(404)

        binding = MetaBinding("ws", "dest", "Instagram Reels", "178414000001", "creator")
        acc = MetaAccount(binding, self._client(handle), self.store)
        acc.save_token("synthetic-meta-token")

        # Loopback media URL rejected
        bad_adapter = MetaAdapter(acc, MetaUpload("p1", "h1", self.path, self.digest, "Caption", "http://127.0.0.1/clip.mp4"))
        with self.assertRaises(DeliveryBlocked):
            bad_adapter.submit("p1", "dest", "h1")

        adapter = MetaAdapter(acc, MetaUpload("p1", "h1", self.path, self.digest, "Caption", "https://cdn.example.com/clip.mp4"))
        res = adapter.submit("p1", "dest", "h1")
        self.assertEqual((res.outcome, res.remote_id), ("accepted", "ig_post_456"))

        # Second submit blocked while session exists
        with self.assertRaises(DeliveryBlocked):
            adapter.submit("p1", "dest", "h1")

        ver = adapter.lookup("p1", "dest", "ig_post_456")
        self.assertEqual((ver.outcome, ver.remote_id), ("verified", "ig_post_456"))

        metrics = adapter.fetch_metrics("ig_post_456")
        self.assertEqual(metrics["views"], 1200)
        self.assertEqual(metrics["likes"], 85)
        self.assertEqual(metrics["comments"], 9)
        self.assertIsNone(metrics["shares"])
        self.assertIsNone(metrics["retention"])

    def test_facebook_reels_and_threads_flows(self):
        def fb_handle(r):
            if r.url.host == "rupload.facebook.com":
                self.assertEqual(r.content, b"meta-clip-bytes")
                return httpx.Response(200, json={"success": True})
            if r.url.path.endswith("/video_reels") and b"upload_phase=start" in r.content:
                return httpx.Response(200, json={"video_id": "fb_vid_789"})
            if r.url.path.endswith("/video_reels") and b"upload_phase=finish" in r.content:
                return httpx.Response(200, json={"success": True})
            if r.url.path.endswith("/fb_vid_789"):
                return httpx.Response(200, json={"id": "fb_vid_789", "status": {"video_status": "ready"}})
            return httpx.Response(404)

        fb_acc = MetaAccount(MetaBinding("ws", "dest_fb", "Facebook Reels", "page_99", "page"), self._client(fb_handle), self.store)
        fb_acc.save_token("fb-token")
        fb = MetaAdapter(fb_acc, MetaUpload("p2", "h2", self.path, self.digest, "FB Reel"))
        self.assertEqual(fb.submit("p2", "dest_fb", "h2").remote_id, "fb_vid_789")
        self.assertEqual(fb.lookup("p2", "dest_fb", "fb_vid_789").outcome, "verified")

        def th_handle(r):
            if r.url.path.endswith("/threads"):
                return httpx.Response(200, json={"id": "th_c_1"})
            if r.url.path.endswith("/threads_publish"):
                return httpx.Response(200, json={"id": "th_p_1"})
            if r.url.path.endswith("/th_p_1"):
                return httpx.Response(200, json={"id": "th_p_1", "permalink": "https://www.threads.net/@u/post/1"})
            return httpx.Response(404)

        th_acc = MetaAccount(MetaBinding("ws", "dest_th", "Threads", "th_user_1", "u"), self._client(th_handle), self.store)
        th_acc.save_token("th-token")
        th = MetaAdapter(th_acc, MetaUpload("p3", "h3", self.path, self.digest, "Hello", "https://cdn.example.com/c.mp4"))
        self.assertEqual(th.submit("p3", "dest_th", "h3").remote_id, "th_p_1")
        self.assertEqual(th.lookup("p3", "dest_th", "th_p_1").outcome, "verified")

    def test_error_mapping_and_host_allowlist(self):
        acc = MetaAccount(MetaBinding("ws", "dest", "Instagram Reels", "123", "u"),
                          self._client(lambda r: httpx.Response(429, headers={"Retry-After": "90"})), self.store)
        acc.save_token("tok")
        with self.assertRaises(MetaError):
            acc.request("GET", "https://evil.example.test/steal")
        adapter = MetaAdapter(acc, MetaUpload("p4", "h4", self.path, self.digest, "Cap", "https://cdn.example.com/v.mp4"))
        res = adapter.submit("p4", "dest", "h4")
        self.assertEqual((res.outcome, res.wait_seconds), ("throttled", 90))
