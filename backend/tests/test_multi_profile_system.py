"""Comprehensive tests for Multi-Profile, Multi-Niche, Multi-Account management (0020).

Verifies:
1. All 8 niche presets and custom profile creation/editing/archiving.
2. Strict zero-mixing isolation across sources, videos, jobs, clips, social accounts,
   watermarks, framing, and auto-sourcing seeds via X-ClipFlow-Profile.
3. 20-profile / 100-account scale drill + active worker profile filtering.
"""
import unittest

import test_operator
from app.models import Video
from app.services import auto_sourcing_service, clip_renderer, profiles_service

API = "http://testserver/api/v1"


class MultiProfileSystemTests(unittest.TestCase):
    setUp = test_operator.OperatorTests.setUp

    def test_review_mode_pins_policy_and_pauses_changes(self):
        url = f"{API}/operator"
        self.api.put(url + "/policy", json={"enabled": False, "expected_updated_at": None})
        stamp = self.api.get(url + "/autopilot").json()["policy"]["updated_at"]
        self.api.put(url + "/policy", json={"enabled": True, "expected_updated_at": stamp})
        self.assertTrue(self.api.get(url + "/autopilot").json()["policy"]["configuration"]["enabled"])
        edit = self.api.put(f"{API}/profiles/default", json={"review_mode": "human_review"})
        self.assertEqual(edit.status_code, 200, edit.text)
        config = self.api.get(url + "/autopilot").json()["policy"]["configuration"]
        self.assertFalse(config["enabled"])
        self.assertTrue(config["human_review_required"])
        self.assertFalse(config["automatic_approval_enabled"])
        self.assertIsNone(edit.json()["stats"]["verified_views"])
        policy = self.api.get(url + "/autopilot").json()["policy"]
        settings = dict(expected_updated_at=policy["updated_at"], human_review_required=False,
                        adaptive_review_enabled=True, automatic_queue_handoff_enabled=True,
                        exceptional_review_minutes=15, high_review_minutes=45, standard_review_minutes=90,
                        maximum_review_minutes=120)
        self.assertEqual(self.api.put(url + "/policy/review", json=settings).status_code, 409)
        self.api.put(f"{API}/profiles/default", json={"review_mode": "hybrid_autopilot"})
        config = self.api.get(url + "/autopilot").json()["policy"]["configuration"]
        self.assertFalse(config["enabled"])
        self.assertTrue(config["automatic_approval_enabled"])

    def test_1_presets_create_edit_pause_and_archive_safety(self):
        presets = self.api.get(f"{API}/profiles/presets").json()["presets"]
        categories = {p["category"] for p in presets}
        for expected in (
            "Influencer Clipping",
            "Entertainment",
            "Sports",
            "Gaming",
            "Movies & TV",
            "Podcasts",
            "Motivation",
            "Custom Niche",
        ):
            self.assertIn(expected, categories)

        # Create Sports profile from preset
        created = self.api.post(
            f"{API}/profiles",
            json={
                "name": "Premier League Clips",
                "slug": "pl-clips",
                "category": "Sports",
                "seed_creators": ["Fabrizio Romano"],
                "seed_channels": ["UCr1RN0y4wq2UlujgYvvH4Fw"],
                "watermark_handle": "@PLClipsHQ",
                "auto_sourcing_enabled": True,
                "auto_sourcing_inactivity_days": 3,
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(body["slug"], "pl-clips")
        self.assertEqual(body["branding"]["watermark_handle"], "@PLClipsHQ")
        self.assertEqual(body["branding"]["framing_mode"], "smart_crop")
        self.assertEqual(body["clipping_rules"]["min_clip_seconds"], 15)
        self.assertEqual(body["publishing"]["daily_post_target"], 6)
        self.assertTrue(body["stats"]["auto_sourcing_enabled"])

        # Duplicate slug rejected
        dup = self.api.post(f"{API}/profiles", json={"name": "Other", "slug": "pl-clips"})
        self.assertEqual(dup.status_code, 409)

        # Edit profile
        upd = self.api.put(
            f"{API}/profiles/pl-clips",
            json={
                "daily_post_target": 10,
                "review_mode": "full_autopilot",
                "status": "paused",
            },
        )
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual(upd.json()["publishing"]["daily_post_target"], 10)
        self.assertEqual(upd.json()["status"], "paused")

        # Paused profile excluded from active worker loop
        active_ids = profiles_service.list_active_workspace_ids(self.db)
        self.assertNotIn(body["id"], active_ids)

        # Default workspace cannot be archived; custom profile can be archived cleanly
        self.assertEqual(self.api.delete(f"{API}/profiles/default").status_code, 409)
        arch = self.api.delete(f"{API}/profiles/pl-clips")
        self.assertEqual(arch.status_code, 200)
        self.assertEqual(arch.json()["status"], "archived")

        # Unknown profile fails closed with 404
        unknown = self.api.get(
            f"{API}/sources", headers={"X-ClipFlow-Profile": "does-not-exist"}
        )
        self.assertEqual(unknown.status_code, 404)

    def test_2_strict_zero_mixing_isolation_across_profiles(self):
        sports = self.api.post(
            f"{API}/profiles",
            json={
                "name": "Sports Hub",
                "slug": "sports-hub",
                "category": "Sports",
                "seed_creators": ["SkySports"],
                "watermark_handle": "@SportsHub",
            },
        ).json()
        gaming = self.api.post(
            f"{API}/profiles",
            json={
                "name": "Gaming Hub",
                "slug": "gaming-hub",
                "category": "Gaming",
                "seed_creators": ["Brookss"],
                "watermark_handle": "@GamingHub",
            },
        ).json()

        # Register distinct YouTube links in each profile
        r_s = self.api.post(
            f"{API}/sources/links",
            headers={"X-ClipFlow-Profile": "sports-hub"},
            json={"links": ["https://www.youtube.com/watch?v=aaaaaaaaaaa"], "niche": "Football"},
        )
        self.assertEqual(r_s.status_code, 200)
        r_g = self.api.post(
            f"{API}/sources/links",
            headers={"X-ClipFlow-Profile": "gaming-hub"},
            json={"links": ["https://www.youtube.com/watch?v=bbbbbbbbbbb"], "niche": "FPS"},
        )
        self.assertEqual(r_g.status_code, 200)

        # Add distinct social accounts to each profile
        self.assertEqual(
            self.api.post(
                f"{API}/distribution/destinations",
                headers={"X-ClipFlow-Profile": "sports-hub"},
                json={
                    "platform": "YouTube Shorts",
                    "handle": "sportshub_yt",
                    "timezone_name": "America/New_York",
                    "daily_limit": 5,
                    "spacing_minutes": 120,
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            self.api.post(
                f"{API}/distribution/destinations",
                headers={"X-ClipFlow-Profile": "gaming-hub"},
                json={
                    "platform": "TikTok",
                    "handle": "gaminghub_tt",
                    "timezone_name": "America/Los_Angeles",
                    "daily_limit": 4,
                    "spacing_minutes": 180,
                },
            ).status_code,
            200,
        )

        # Verify STRICT source & account & clip isolation (zero cross-profile leakage!)
        sports_sources = self.api.get(
            f"{API}/sources", headers={"X-ClipFlow-Profile": "sports-hub"}
        ).json()
        gaming_sources = self.api.get(
            f"{API}/sources", headers={"X-ClipFlow-Profile": "gaming-hub"}
        ).json()
        self.assertEqual([r["identity"] for r in sports_sources["rows"]], ["youtube:aaaaaaaaaaa"])
        self.assertEqual([r["identity"] for r in gaming_sources["rows"]], ["youtube:bbbbbbbbbbb"])

        sports_dests = self.api.get(
            f"{API}/distribution", headers={"X-ClipFlow-Profile": "sports-hub"}
        ).json()["destinations"]
        gaming_dests = self.api.get(
            f"{API}/distribution", headers={"X-ClipFlow-Profile": "gaming-hub"}
        ).json()["destinations"]
        self.assertEqual([d["handle"] for d in sports_dests], ["sportshub_yt"])
        self.assertEqual([d["handle"] for d in gaming_dests], ["gaminghub_tt"])

        # Clips & videos from default workspace MUST NOT leak into sports-hub or gaming-hub!
        default_clips = self.api.get(f"{API}/clips").json()["total"]
        sports_clips = self.api.get(
            f"{API}/clips", headers={"X-ClipFlow-Profile": "sports-hub"}
        ).json()["total"]
        self.assertGreater(default_clips, 0)
        self.assertEqual(sports_clips, 0)

        # Per-profile branding isolation: watermark & framing resolved strictly per video's workspace
        v_s = Video(
            workspace_id=sports["id"],
            original_filename="goal.mp4",
            stored_filename="goal.mp4",
            file_size_bytes=100,
        )
        v_g = Video(
            workspace_id=gaming["id"],
            original_filename="clutch.mp4",
            stored_filename="clutch.mp4",
            file_size_bytes=100,
        )
        self.db.add_all([v_s, v_g])
        self.db.commit()

        self.assertEqual(clip_renderer.workspace_watermark(v_s.id, db=self.db), "@SportsHub")
        self.assertEqual(clip_renderer.workspace_watermark(v_g.id, db=self.db), "@GamingHub")
        self.assertEqual(clip_renderer.workspace_profile_settings(v_s.id, db=self.db)["framing_mode"], "smart_crop")
        self.assertEqual(clip_renderer.workspace_profile_settings(v_g.id, db=self.db)["framing_mode"], "blur_fill")

        # Auto-sourcing extracts profile-configured seed creators automatically
        sports_seeds = auto_sourcing_service.extract_registered_seeds(self.db, sports["id"])
        self.assertTrue(any(s["creator"] == "SkySports" for s in sports_seeds))
        self.assertFalse(any(s["creator"] == "Brookss" for s in sports_seeds))

    def test_3_scale_20_profiles_and_100_social_accounts(self):
        platforms = ["TikTok", "Instagram Reels", "Facebook Reels", "YouTube Shorts", "X"]
        for i in range(1, 21):
            slug = f"brand-{i:02d}"
            res = self.api.post(
                f"{API}/profiles",
                json={
                    "name": f"Brand {i:02d}",
                    "slug": slug,
                    "category": "Custom Niche",
                    "watermark_handle": f"@Brand{i:02d}",
                },
            )
            self.assertEqual(res.status_code, 201, res.text)
            for idx, platform in enumerate(platforms, 1):
                acc = self.api.post(
                    f"{API}/distribution/destinations",
                    headers={"X-ClipFlow-Profile": slug},
                    json={
                        "platform": platform,
                        "handle": f"brand{i:02d}_acct{idx}",
                        "timezone_name": "America/Detroit",
                        "daily_limit": 3,
                        "spacing_minutes": 180,
                    },
                )
                self.assertEqual(acc.status_code, 200, acc.text)

        summary = self.api.get(f"{API}/profiles").json()
        self.assertGreaterEqual(summary["totals"]["total_profiles"], 21)  # default + 20 brands
        self.assertEqual(summary["totals"]["total_accounts"], 100)
        # Spot-check brand-17 has strictly its own 5 accounts
        b17 = next(p for p in summary["profiles"] if p["slug"] == "brand-17")
        self.assertEqual(len(b17["stats"]["accounts"]), 5)
        self.assertTrue(all(a["handle"].startswith("brand17_") for a in b17["stats"]["accounts"]))

    def test_foreign_media_and_mutations_are_hidden(self):
        from sqlalchemy import select
        from app.models import ClipAsset, ProcessingJob
        profile = self.api.post(f"{API}/profiles", json={"name": "Other", "slug": "other"})
        self.assertEqual(profile.status_code, 201, profile.text)
        clip = self.db.scalar(select(ClipAsset.id))
        job = self.db.scalar(select(ProcessingJob.id))
        for method, route in [
            ("GET", f"videos/{self.video_id}/file"),
            ("POST", f"videos/{self.video_id}/process"),
            ("GET", f"jobs/{job}"),
            ("POST", f"jobs/{job}/retry"),
            ("GET", f"clips/{clip}/download"),
            ("POST", f"clips/{clip}/approve"),
            ("POST", f"clips/{clip}/rescore"),
            ("GET", f"clips/{clip}/captions"),
        ]:
            with self.subTest(route=route):
                response = self.api.request(method, f"{API}/{route}?profile=other", json={})
                self.assertEqual(response.status_code, 404, response.text)
        result = self.api.get(f"{API}/profiles").json()
        self.assertIn("processing", [w["name"] for w in result["workers"]])
        other = next(p for p in result["profiles"] if p["slug"] == "other")
        self.assertEqual(other["stats"]["jobs"], {})

    def test_operator_cycle_binds_review_and_handoff_to_selected_profile(self):
        from unittest.mock import patch
        profile = self.api.post(f"{API}/profiles", json={"name": "Other", "slug": "other"}).json()
        with (patch("app.services.autopilot_cycle_service.discover_autopilot_work",
                    return_value=[]) as discovery,
              patch("app.services.autopilot_handoff_service.run_handoff_batch",
                    return_value={"queued": 0, "blocked": 0}) as handoff):
            result = self.api.post(f"{API}/operator/autopilot/run",
                                   headers={"X-ClipFlow-Profile": "other"}, json={})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["publishing_authorized"])
        self.assertTrue(result.json()["dry_run"])
        self.assertEqual(discovery.call_args.kwargs["workspace_id"], profile["id"])
        self.assertEqual(handoff.call_args.kwargs["workspace_id"], profile["id"])
