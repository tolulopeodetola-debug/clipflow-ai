from dataclasses import replace
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx

from app.services.youtube_auth import Account, Binding, Consent, YouTubeError, SCOPES, TOKEN, REVOKE, API
from app.services.youtube_delivery import YouTubeAdapter, Upload, UPLOAD
from app.services.delivery_journal import DeliveryBlocked

CHANNEL = "UC"+"a"*22
VIDEO = "b"*11


class Store:
    def __init__(self):
        self.rows = {}

    def get_password(self, service, key):
        return self.rows.get(key)

    def set_password(self, service, key, value):
        self.rows[key] = value

    def delete_password(self, service, key):
        del self.rows[key]


class YouTubeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,CLIPFLOW_GOOGLE_CLIENT_ID="test",
                                     CLIPFLOW_GOOGLE_CLIENT_SECRET="test-secret"))
        self.store = Store()
        self.channel = CHANNEL
        self.handle = "@example"
        self.scopes = " ".join(SCOPES)
        self.requests = []
        self.http = self.enterContext(httpx.Client(transport=httpx.MockTransport(self.handle_request)))
        self.binding = Binding("workspace","destination",CHANNEL,"example")
        self.account = Account(self.binding,self.http,self.store)
        self.account.save("synthetic-grant")
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"clip.mp4"
        self.path.write_bytes(b"synthetic")
        self.upload = Upload("plan","handoff",self.path,hashlib.sha256(b"synthetic").hexdigest(),
                             "Test","Description","public",False,False)
        self.adapter = YouTubeAdapter(self.account,self.upload)
        self.location = UPLOAD+"?upload_id=synthetic"
        self.status = 200
        self.privacy = "public"
        self.remote_channel = CHANNEL
        self.interrupt = False
        self.probe_status = 201
        self.stats = {}

    def handle_request(self,r):
        self.requests.append(r)
        path = str(r.url).split("?")[0]
        if path==TOKEN:
            return httpx.Response(200,json=dict(access_token="synthetic-access",token_type="Bearer",
                scope=self.scopes,refresh_token="synthetic-grant"))
        if path==REVOKE:
            return httpx.Response(self.status)
        self.assertEqual(r.headers["authorization"],"Bearer synthetic-access")
        if path==API+"channels":
            return httpx.Response(200,json={"items":[{"id":self.channel,"snippet":{"customUrl":self.handle}}]})
        if path==UPLOAD and r.method=="POST":
            self.assertEqual(r.headers["x-upload-content-length"],"9")
            return httpx.Response(self.status,headers={"Location":self.location,"Retry-After":"120"})
        if path==UPLOAD and r.method=="PUT":
            if r.content:
                self.assertEqual(r.content,b"synthetic")
                if self.interrupt:
                    raise httpx.ReadTimeout("synthetic")
            else:
                self.assertEqual(r.headers["content-range"],"bytes */9")
            return httpx.Response(self.probe_status,json={"id":VIDEO})
        self.assertEqual(path,API+"videos")
        return httpx.Response(200,json={"items":[{"id":VIDEO,"statistics":self.stats,"snippet":{"channelId":self.remote_channel},
            "status":{"privacyStatus":self.privacy,"uploadStatus":"processed"}}]})

    def submit(self):
        return self.adapter.submit("plan","destination","handoff")

    def test_callback_replay_and_expiry(self):
        c = Consent("http://127.0.0.1:12345/callback")
        params = parse_qs(urlsplit(c.url("test")).query)
        self.assertEqual(params["code_challenge_method"],["S256"])
        self.assertNotIn(c.verifier,c.url("test"))
        path = "/callback?state="+c.state+"&code=synthetic"
        for bad in (path+"&code=a",path+"&state=a",path.replace(c.state,"wrong"),path+"&error=denied"):
            with self.assertRaises(YouTubeError):
                c.consume(bad)
        self.assertEqual(c.consume(path),"synthetic")
        with self.assertRaises(YouTubeError):
            c.consume(path)
        with self.assertRaises(YouTubeError):
            Consent(c.redirect,state=c.state,deadline=0).consume(path)

    def test_connect_refresh_and_revocation(self):
        self.store.rows.clear()
        with patch("app.services.youtube_auth.browser_consent",return_value={"code":"synthetic"}):
            self.account.connect()
        self.assertEqual(self.account.access(),"synthetic-access")
        self.status=503
        with self.assertRaises(YouTubeError):
            self.account.disconnect()
        self.assertTrue(self.store.rows)
        self.status=200
        self.account.disconnect()
        self.assertFalse(self.store.rows)

    def test_identity_and_scope(self):
        for field,bad in (("channel","other"),("handle","@wrong"),("scopes","")):
            with patch.object(self,field,bad), self.assertRaises(YouTubeError):
                self.submit()
        self.assertFalse(any(r.url.path.startswith("/upload") for r in self.requests))

    def test_verify_remote_channel_and_visibility(self):
        result = self.submit()
        self.assertEqual((result.outcome,result.remote_id),("accepted",VIDEO))
        for field,bad in (("privacy","private"),("remote_channel","wrong")):
            with patch.object(self,field,bad):
                self.assertEqual(self.adapter.lookup("plan","destination",VIDEO).outcome,"unknown")
        self.assertEqual(self.adapter.lookup("plan","destination",VIDEO).outcome,"verified")
        with self.assertRaises(DeliveryBlocked):
            self.submit()

    def test_timeout_probes_without_resubmission(self):
        self.interrupt=True
        self.assertEqual(self.submit().outcome,"unknown")
        self.probe_status=308
        self.assertEqual(self.adapter.lookup("plan","destination",None).outcome,"unknown")
        self.probe_status=201
        self.assertEqual(self.adapter.lookup("plan","destination",None).remote_id,VIDEO)
        self.assertEqual(sum(r.method=="PUT" and bool(r.content) for r in self.requests),1)

    def test_block_unsafe_upload_location(self):
        self.location = "https://example.test/upload"
        with self.assertRaises(DeliveryBlocked):
            self.submit()
        self.assertFalse(any(r.method=="PUT" for r in self.requests))

    def test_rejected_before_upload(self):
        for code,state in ((401,"expired"),(403,"denied"),(429,"throttled"),(503,"unknown")):
            self.status=code
            self.assertEqual(self.submit().outcome,state)
        self.assertFalse(any(r.method=="PUT" for r in self.requests))

    def test_binding_and_media_integrity(self):
        with self.assertRaises(DeliveryBlocked):
            self.adapter.submit("other","destination","handoff")
        with self.assertRaises(DeliveryBlocked):
            replace(self.upload,privacy="").metadata()
        self.path.write_bytes(b"changed")
        with self.assertRaises(DeliveryBlocked):
            self.submit()
        self.assertFalse(self.requests)

    def test_network_boundary_and_redaction(self):
        from app.services.youtube_auth import client, request
        with patch("app.services.youtube_auth.HTTPSConnection") as connection, client() as transport:
            with self.assertRaises(YouTubeError):
                request(transport,"GET","https://example.test/")
            connection.assert_not_called()
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"accepted":true}'
            response.getheader.side_effect = lambda name, default: default
            self.assertTrue(request(transport,"POST",TOKEN,data={"code":"synthetic"}).json()["accepted"])
            args = connection.return_value.request.call_args
            self.assertEqual(args.args,("POST","/token"))
            self.assertEqual(args.kwargs["body"],b"code=synthetic")
            connection.return_value.request.side_effect = TimeoutError("private material")
            with self.assertRaises(YouTubeError) as exc:
                request(transport,"GET",API+"channels")
            self.assertNotIn("private material",str(exc.exception))
            self.assertEqual(connection.return_value.close.call_count,2)

    def test_private_and_unlisted_do_not_count_as_public(self):
        for privacy in ("unlisted","private"):
            adapter = YouTubeAdapter(self.account,replace(self.upload,privacy=privacy))
            self.assertEqual(adapter.lookup("plan","destination",VIDEO).outcome,"unknown")

    def test_metrics_only_for_verified_owner_and_public_media(self):
        from app.services.youtube_metrics import counters
        self.stats = dict(viewCount="0",likeCount="123",commentCount="unknown")
        result = counters(self.account,VIDEO)
        self.assertEqual(result["views"],0)
        self.assertEqual(result["likes"],123)
        self.assertIsNone(result["comments"])
        self.assertIsNone(result["retention"])
        with patch.object(self,"remote_channel","another"), self.assertRaises(YouTubeError):
            counters(self.account,VIDEO)
        self.privacy = "private"
        with self.assertRaises(YouTubeError):
            counters(self.account,VIDEO)
