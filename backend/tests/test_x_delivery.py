import hashlib
from pathlib import Path
import tempfile
import unittest

import httpx

from app.services.delivery_journal import DeliveryBlocked
from app.services.x_delivery import XAccount, XAdapter, XBinding, XError, XUpload
from test_youtube_delivery import Store


class XDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "clip.mp4"
        self.path.write_bytes(b"x-video-bytes")
        self.digest = hashlib.sha256(b"x-video-bytes").hexdigest()

    def _client(self, handler):
        return self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))

    def test_chunked_upload_post_verify_and_metrics(self):
        calls = []

        def handle(r):
            calls.append((r.method, str(r.url)))
            if r.url.host == "upload.x.com":
                if r.method == "GET":
                    return httpx.Response(200, json={"processing_info": {"state": "succeeded"}})
                if b"command=INIT" in r.content:
                    return httpx.Response(202, json={"media_id_string": "9001"})
                if b"command=FINALIZE" in r.content:
                    return httpx.Response(200, json={"media_id_string": "9001", "processing_info": {"state": "pending"}})
                return httpx.Response(204)
            if r.method == "POST" and r.url.path == "/2/tweets":
                return httpx.Response(201, json={"data": {"id": "1888888888"}})
            if r.method == "GET" and r.url.path == "/2/tweets/1888888888":
                return httpx.Response(200, json={"data": {
                    "id": "1888888888",
                    "author_id": "424242",
                    "public_metrics": {
                        "impression_count": 3400,
                        "like_count": 210,
                        "reply_count": 14,
                        "retweet_count": 33,
                    },
                }})
            return httpx.Response(404)

        acc = XAccount(XBinding("ws", "dest_x", "424242", "owner"), self._client(handle), self.store)
        acc.save_token("synthetic-x-token")
        adapter = XAdapter(acc, XUpload("p1", "h1", self.path, self.digest, "New clip live!"))

        res = adapter.submit("p1", "dest_x", "h1")
        self.assertEqual((res.outcome, res.remote_id), ("accepted", "1888888888"))

        # Prevent duplicate submission once session exists
        with self.assertRaises(DeliveryBlocked):
            adapter.submit("p1", "dest_x", "h1")

        # Verify ownership and receipt
        ver = adapter.lookup("p1", "dest_x", "1888888888")
        self.assertEqual((ver.outcome, ver.remote_id), ("verified", "1888888888"))

        # Unknown remote_id fails closed
        self.assertEqual(adapter.lookup("p1", "dest_x", None).outcome, "unknown")

        # Metrics
        metrics = adapter.fetch_metrics("1888888888")
        self.assertEqual(metrics["views"], 3400)
        self.assertEqual(metrics["likes"], 210)
        self.assertEqual(metrics["comments"], 14)
        self.assertEqual(metrics["shares"], 33)
        self.assertIsNone(metrics["retention"])

    def test_auth_errors_text_limit_and_host_allowlist(self):
        acc = XAccount(XBinding("ws", "dest_x", "424242", "owner"),
                       self._client(lambda r: httpx.Response(401)), self.store)
        acc.save_token("tok")
        with self.assertRaises(XError):
            acc.request("GET", "https://evil.example.test/2/tweets")

        too_long = XAdapter(acc, XUpload("p2", "h2", self.path, self.digest, "a" * 281))
        with self.assertRaises(DeliveryBlocked):
            too_long.submit("p2", "dest_x", "h2")

        adapter = XAdapter(acc, XUpload("p3", "h3", self.path, self.digest, "Valid text"))
        self.assertEqual(adapter.submit("p3", "dest_x", "h3").outcome, "expired")
