"""actuals_pull: what the accounts show, written to Studio Actual, idempotently, linked only to posts already out."""

from __future__ import annotations

import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from jarz_social.services.studio import actual_rules
from jarz_social.services.studio.jobs import actuals_pull as ap
from jarz_social.services.studio.publish import hand
from jarz_social.tests.studio.jobs._world import NOW, World


def LOCAL(t):
	return t.astimezone(timezone(timedelta(hours=2))).replace(tzinfo=None)


def item(ext="111", platform="instagram", kind="feed", at=datetime(2026, 11, 25, 12, 0), caption="Seven layers #Jarz", **kw):
	return {"platform": platform, "kind": kind, "ext_id": ext, "permalink": f"https://x.test/{ext}", "posted_at": at, "caption": caption, "thumb_url": "", **kw}


class TestNormalise(unittest.TestCase):
	def test_instagram_media_kinds_and_time(self):
		m = {"id": "1", "caption": "hi", "media_type": "VIDEO", "media_product_type": "REELS", "permalink": "p", "timestamp": "2026-11-25T10:00:00+0000", "thumbnail_url": "t"}
		out = ap.normalize_ig(m, convert=LOCAL)
		self.assertEqual((out["kind"], out["posted_at"], out["thumb_url"], out["platform"]), ("reel", datetime(2026, 11, 25, 12, 0), "t", "instagram"))
		self.assertEqual(ap.normalize_ig({**m, "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED"}, convert=LOCAL)["kind"], "carousel")
		self.assertEqual(ap.normalize_ig({**m, "media_type": "IMAGE", "media_product_type": "FEED"}, convert=LOCAL)["kind"], "feed")
		self.assertEqual(ap.normalize_ig(m, story=True, convert=LOCAL)["kind"], "story")
		self.assertIsNone(ap.normalize_ig({"id": "1"}))
		self.assertIsNone(ap.normalize_ig({"timestamp": "2026-11-25T10:00:00Z"}))

	def test_facebook_and_tiktok(self):
		fb = ap.normalize_fb({"id": "9_8", "created_time": "2026-11-25T10:00:00+0000", "message": "m", "attachments": {"data": [{"media_type": "video"}]}}, convert=LOCAL)
		self.assertEqual((fb["platform"], fb["kind"], fb["ext_id"]), ("facebook", "reel", "9_8"))
		self.assertEqual(ap.normalize_fb({"id": "1", "created_time": "2026-11-25T10:00:00Z"}, convert=LOCAL)["kind"], "feed")
		stamp = int(datetime(2026, 11, 25, 10, tzinfo=timezone.utc).timestamp())
		tt = ap.normalize_tiktok({"id": "7", "create_time": stamp, "video_description": "d"}, convert=LOCAL)
		self.assertEqual((tt["platform"], tt["kind"], tt["posted_at"], tt["caption"]), ("tiktok", "reel", datetime(2026, 11, 25, 12, 0), "d"))
		self.assertIsNone(ap.normalize_tiktok({"id": "7"}))

	def test_timestamps(self):
		for text in ("2026-11-25T10:00:00+0000", "2026-11-25T10:00:00Z", "2026-11-25T10:00:00+00:00"):
			self.assertEqual(ap.parse_ts(text).utcoffset(), timedelta(0))
		self.assertIsNone(ap.parse_ts("soon"))


class TestPlan(unittest.TestCase):
	def test_new_changed_unchanged_and_repeats(self):
		a, b = item("1"), item("2")
		existing = {"instagram:1": {**a}, "instagram:2": {**b, "caption": "old"}}
		out = ap.plan_upserts([a, b, item("3"), item("3")], existing)
		self.assertEqual([(r["action"], r["name"]) for r in out], [("update", "instagram:2"), ("create", "instagram:3")])
		self.assertEqual(out[0]["values"], {"caption": "Seven layers #Jarz"})  # only what changed

	def test_a_missing_value_never_blanks_a_stored_one(self):
		out = ap.plan_upserts([item("1", caption="")], {"instagram:1": {**item("1"), "caption": "kept"}})
		self.assertEqual(out, [])

	def test_a_time_inside_the_same_minute_is_unchanged(self):
		a = item("1", at=datetime(2026, 11, 25, 12, 0, 30))
		self.assertEqual(ap.plan_upserts([a], {"instagram:1": {**item("1")}}), [])


def actual(name, platform="instagram", ext="1", kind="feed", caption="Seven layers", at=datetime(2026, 11, 25, 12, 0), **kw):
	return {"name": name, "platform": platform, "ext_id": ext, "kind": kind, "caption": caption, "posted_at": at, "post": None, "match": "", **kw}


def post(name, status="Published", **kw):
	row = {"name": name, "status": status, "ig_media_id": None, "fb_post_id": None, "studio_channel": "Feed reel", "post_to_tiktok": 0, "published_at": datetime(2026, 11, 25, 12, 5), "caption": "Seven layers #Jarz"}
	row.update(kw)
	return row


class TestMatch(unittest.TestCase):
	def test_by_id(self):
		a1, a2 = actual("instagram:1", ext="1"), actual("facebook:9_8", "facebook", "9_8")
		p1, p2 = post("SP-1", ig_media_id="1", caption="other"), post("SP-2", fb_post_id="8", caption="other")
		out = ap.match_actuals([a1, a2], [p1, p2])
		self.assertEqual(sorted((m["actual"], m["post"], m["score"], m["how"]) for m in out), [("facebook:9_8", "SP-2", 1.0, "id"), ("instagram:1", "SP-1", 1.0, "id")])

	def test_caption_inside_the_window_scores_lower_and_outside_is_left(self):
		a = actual("instagram:1")
		self.assertEqual(ap.match_actuals([a], [post("SP-1")])[0]["how"], "caption")
		self.assertEqual(ap.match_actuals([a], [post("SP-1", published_at=datetime(2026, 11, 25, 20, 0))]), [])
		self.assertEqual(ap.match_actuals([a], [post("SP-1", caption="")]), [])

	def test_only_posts_already_out_are_linked(self):
		self.assertEqual(ap.match_actuals([actual("instagram:1")], [post("SP-1", status="Scheduled", ig_media_id="1")]), [])

	def test_a_persons_choice_and_a_taken_post_are_left_alone(self):
		self.assertEqual(ap.match_actuals([actual("instagram:1", match="ignored")], [post("SP-1", ig_media_id="1")]), [])
		self.assertEqual(ap.match_actuals([actual("instagram:1", match="hand", post="SP-9")], [post("SP-1", ig_media_id="1")]), [])
		self.assertEqual(ap.match_actuals([actual("instagram:1")], [post("SP-1", ig_media_id="1")], taken=[("instagram", "SP-1")]), [])

	def test_a_post_owns_one_actual_per_platform_and_the_platform_must_fit(self):
		a1, a2 = actual("instagram:1", ext="1"), actual("instagram:2", ext="2", at=datetime(2026, 11, 25, 12, 30))
		self.assertEqual([m["actual"] for m in ap.match_actuals([a1, a2], [post("SP-1")])], ["instagram:1"])
		tt = actual("tiktok:5", "tiktok", "5", "reel")
		self.assertEqual(ap.match_actuals([tt], [post("SP-1", studio_channel="Feed reel")]), [])
		self.assertEqual(ap.match_actuals([tt], [post("SP-T", studio_channel="TikTok")])[0]["post"], "SP-T")

	def test_a_story_is_never_matched_by_caption(self):
		self.assertEqual(ap.match_actuals([actual("instagram:1", kind="story")], [post("SP-1")]), [])


class Base(World):
	def setUp(self):
		super().setUp()
		self.site.validators["Studio Actual"] = lambda d: setattr(d, "name", actual_rules.actual_name(d.platform, d.ext_id)) if not d.name else None

	def pull(self, items, errors=(), ok=None, now=NOW):
		self.cache.delete_value(ap.THROTTLE_KEY)
		got = {"items": items, "errors": list(errors)}
		if ok is not None:
			got["ok"] = ok
		return ap.run(now, fetcher=lambda since: got)

	def row(self, name):
		return self.site.row("Studio Actual", name)


class TestRun(Base):
	def test_it_writes_new_posts_and_a_second_run_changes_nothing(self):
		out = self.pull([item("1"), item("2", kind="reel")])
		self.assertEqual((out["status"], out["counts"]["created"], out["counts"]["fetched"]), ("ok", 2, 2))
		r = self.row("instagram:1")
		self.assertEqual((r["kind"], r["permalink"], r["synced_at"]), ("feed", "https://x.test/1", NOW))
		before = [dict(x) for x in self.site.rows("Studio Actual")]
		again = self.pull([item("1"), item("2", kind="reel")], now=NOW + timedelta(minutes=20))
		self.assertEqual(again["counts"].get("created", 0) + again["counts"].get("updated", 0), 0)
		self.assertEqual([dict(x) for x in self.site.rows("Studio Actual")], before)

	def test_a_changed_caption_is_updated_and_the_match_is_kept(self):
		self.pull([item("1")])
		self.site.set_value("Studio Actual", "instagram:1", {"post": "SP-1", "match": "hand"})
		out = self.pull([item("1", caption="New caption")])
		self.assertEqual(out["counts"]["updated"], 1)
		r = self.row("instagram:1")
		self.assertEqual((r["caption"], r["post"], r["match"]), ("New caption", "SP-1", "hand"))

	def test_it_links_a_post_that_is_already_out_and_changes_nothing_else(self):
		self.site.add("Social Post", name="SP-1", status="Published", ig_media_id="1", studio_channel="Feed reel", caption="x", published_at=datetime(2026, 11, 25, 12, 1))
		self.site.add("Social Post", name="SP-2", status="Scheduled", studio_channel="Feed static", caption="Seven layers", slot_time=datetime(2026, 11, 25, 12, 0))
		out = self.pull([item("1"), item("2", caption="Seven layers")])
		self.assertEqual(out["counts"]["linked"], 1)
		r = self.row("instagram:1")
		self.assertEqual((r["post"], r["match"], r["score"]), ("SP-1", "auto", 1.0))
		self.assertIsNone(self.row("instagram:2").get("post"))  # a planned post is matched by hand-post detection or a person
		self.assertEqual(self.site.row("Social Post", "SP-2")["status"], "Scheduled")
		self.assertEqual(self.notes(), [])

	def test_it_runs_in_shadow_and_notifies_nobody(self):
		self.shadow()
		out = self.pull([item("1")])
		self.assertEqual((out["status"], out["counts"]["created"]), ("ok", 1))
		self.assertEqual(self.notes(), [])

	def test_it_runs_no_more_often_than_every_14_minutes(self):
		self.pull([item("1")])

		def boom(since):
			raise AssertionError("fetched twice")

		out = ap.run(NOW + timedelta(minutes=5), fetcher=boom)
		self.assertEqual(out["counts"], {"throttled": 1})

	def test_without_a_token_nothing_is_read_and_it_is_not_a_failure(self):
		with mock.patch.object(ap, "configured", return_value=False):
			out = ap.run(NOW)
		self.assertEqual((out["status"], out["counts"]), ("ok", {"no_token": 1}))

	def test_a_meta_pause_skips_the_run(self):
		with mock.patch.object(ap, "configured", return_value=True), mock.patch("jarz_social.services.meta_client.should_defer", return_value=True):
			out = ap.run(NOW)
		self.assertEqual(out["counts"], {"deferred": 1})

	def test_one_platform_failing_keeps_the_others(self):
		out = self.pull([item("1")], errors=["facebook: boom"], ok=["instagram"])
		self.assertEqual((out["status"], out["counts"]["created"], out["counts"]["errors"]), ("ok", 1, 1))
		self.assertIn("facebook: boom", out["errors"][0])

	def test_every_platform_failing_fails_the_run(self):
		out = self.pull([], errors=["instagram: boom", "facebook: boom"], ok=[])
		self.assertEqual(out["status"], "failed")

	def test_a_quiet_account_is_a_good_run(self):
		self.assertEqual(self.pull([])["status"], "ok")

	def test_the_good_fetch_is_stamped_for_hand_post_detection(self):
		self.pull([item("1")])
		self.assertIsNotNone(self.cache.get_value(ap.OK_STAMP_KEY))


class TestHandPostsReadTheActuals(Base):
	def test_no_stamp_means_the_tick_fetches_itself(self):
		self.assertIsNone(hand.media_from_actuals(NOW))

	def test_fresh_actuals_become_account_media(self):
		self.pull([item("1"), item("2", kind="carousel"), item("3", kind="reel"), item("9_4", platform="facebook")])
		media = hand.media_from_actuals(NOW)
		self.assertEqual(sorted((m["id"], m["media_type"]) for m in media), [("1", "IMAGE"), ("2", "CAROUSEL_ALBUM")])
		self.cache.set_value(ap.OK_STAMP_KEY, time.time() - 3 * 3600)
		self.assertIsNone(hand.media_from_actuals(NOW))  # too old: not trusted

	def test_hand_check_matches_a_static_without_a_graph_read(self):
		self.pull([item("55", caption="Seven layers #Jarz", at=datetime(2026, 11, 25, 13, 50))])
		self.site.add("Social Post", name="SP-S", status="Scheduled", studio_channel="Feed static", caption="Seven layers", slot_time=datetime(2026, 11, 25, 14, 0), modified=NOW, posting_mode="By hand")
		with (
			mock.patch.object(hand, "fetch_account_media", side_effect=AssertionError("fetched")),
			mock.patch.object(hand, "apply_match") as apply,
			mock.patch.object(hand.tell, "ready_to_post"),
			mock.patch.object(hand.tell, "hand_late"),
			mock.patch("jarz_social.services.studio.publish.schedule.first_asset_types", return_value={}),
			mock.patch("jarz_social.services.studio.publish.schedule.posted_by_system", return_value=False),
		):
			out = hand.hand_check(NOW)
		self.assertEqual(out["matched"], ["SP-S"])
		self.assertEqual(apply.call_args.args[0]["media"]["id"], "55")


class TestFetchers(Base):
	"""The Graph glue with a fake ``graph_get``: GET only, paged, the stories failing is not a failure."""

	def settings(self, **kw):
		values = {"ig_user_id": "IG1", "fb_page_id": "PG1", "tiktok_enabled": 0, **kw}
		doc = mock.MagicMock()
		doc.get.side_effect = lambda k, d=None: values.get(k, d)
		doc.get_password.return_value = "tok"
		return mock.patch.object(ap, "_settings", return_value=doc)

	def test_instagram_pages_until_old_and_reads_stories(self):
		calls = []

		def graph_get(path, params=None, token=None, **kw):
			calls.append((path, kw))
			if path.endswith("/stories"):
				raise RuntimeError("no stories scope")
			if "after" not in params:
				return {"data": [{"id": "1", "timestamp": "2026-11-25T10:00:00+0000", "media_type": "IMAGE"}], "paging": {"cursors": {"after": "c"}, "next": "n"}}
			return {"data": [{"id": "2", "timestamp": "2026-11-24T10:00:00+0000", "media_type": "IMAGE"}], "paging": {}}

		with self.settings(), mock.patch("jarz_social.services.meta_client.graph_get", graph_get), mock.patch.object(ap.hand, "_to_site", LOCAL):
			out = ap.fetch_instagram(datetime(2026, 11, 20))
		self.assertEqual([i["ext_id"] for i in out], ["1", "2"])
		self.assertTrue(all(kw.get("log") is False for _p, kw in calls))  # a poll never fills the Publish Log

	def test_facebook_uses_the_page_token_and_tiktok_waits_for_the_posting_host(self):
		seen = []

		def graph_get(path, params=None, token=None, **kw):
			seen.append((path, token))
			if path == "/PG1":
				return {"access_token": "page-tok"}
			return {"data": [{"id": "PG1_5", "created_time": "2026-11-25T10:00:00+0000", "message": "m"}], "paging": {}}

		with self.settings(), mock.patch("jarz_social.services.meta_client.graph_get", graph_get), mock.patch.object(ap.hand, "_to_site", LOCAL):
			out = ap.fetch_facebook(datetime(2026, 11, 20))
			self.assertEqual(ap.fetch_tiktok(datetime(2026, 11, 20)), [])  # no studio_publish_host: nothing is read
		self.assertEqual(out[0]["ext_id"], "PG1_5")
		self.assertEqual(seen[-1][1], "page-tok")

	def test_fetch_all_isolates_a_failing_platform(self):
		with mock.patch.object(ap, "fetch_instagram", return_value=[item("1")]), mock.patch.object(ap, "fetch_facebook", side_effect=RuntimeError("down")), mock.patch.object(ap, "fetch_tiktok", return_value=[]):
			out = ap.fetch_all(datetime(2026, 11, 20))
		self.assertEqual((len(out["items"]), out["ok"], len(out["errors"])), (1, ["instagram", "tiktok"], 1))

	def test_configured_needs_a_token_and_an_account(self):
		with self.settings():
			self.assertTrue(ap.configured())
		with self.settings(ig_user_id="", fb_page_id=""):
			self.assertFalse(ap.configured())
		with mock.patch.object(ap, "_settings", side_effect=RuntimeError):
			self.assertFalse(ap.configured())


if __name__ == "__main__":
	unittest.main()
