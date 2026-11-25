"""services/studio/derived.py: the content group's derived fields as pure functions (DATA_MODEL section 10)."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from jarz_social.services.studio import derived as d

NOW = datetime(2026, 11, 25, 14, 0)


class TestWeek(unittest.TestCase):
	def test_a_week_starts_on_saturday_and_ends_on_friday(self):
		self.assertEqual(d.week_start(date(2026, 11, 25)), date(2026, 11, 21))  # Wednesday
		self.assertEqual(d.week_start(date(2026, 11, 21)), date(2026, 11, 21))  # Saturday itself
		self.assertEqual(d.week_start(date(2026, 11, 27)), date(2026, 11, 21))  # Friday
		self.assertEqual(d.week_start("2026-11-28"), date(2026, 11, 28))
		self.assertEqual(d.week_end(date(2026, 11, 25)), date(2026, 11, 27))
		self.assertEqual(d.week_start(datetime(2026, 11, 22, 23, 59)), date(2026, 11, 21))
		with self.assertRaises(ValueError):
			d.week_start(None)


class TestShelf(unittest.TestCase):
	def test_the_first_matching_shelf_wins(self):
		self.assertEqual(d.shelf_of("Mango round 2 paid", ""), "Mango")
		self.assertEqual(d.shelf_of("UGC review batch", ""), "Customer reviews")
		self.assertEqual(d.shelf_of("", "kitchen-clips"), "Kitchen footage")
		self.assertEqual(d.shelf_of("Test Round 2b", ""), "Paid rounds")
		self.assertEqual(d.shelf_of("Statics: favourites", ""), "Statics")
		self.assertEqual(d.shelf_of("Lotus swap fixes", ""), "Fixes and new versions")
		self.assertEqual(d.shelf_of(None, None), "Other")
		self.assertEqual(d.SHELVES[-1], "Other")

	def test_every_shelf_but_other_has_words(self):
		self.assertEqual(set(d.SHELVES) - {s for s, _ in d._SHELF_WORDS}, {"Other"})


class TestCurrent(unittest.TestCase):
	def test_tags_and_retired(self):
		self.assertEqual(d.tags_of("a\n\n b "), ["a", "b"])
		self.assertEqual(d.tags_of(["x", " "]), ["x"])
		self.assertEqual(d.tags_of(None), [])
		self.assertTrue(d.is_retired_by_tag("Withdrawn: wrong label"))
		self.assertTrue(d.is_retired_by_tag("ok\nold version 2"))
		self.assertFalse(d.is_retired_by_tag("Not retired"))

	def test_current_version_is_the_highest_not_hidden_not_retired(self):
		rows = [
			{"name": "a-v1", "version_no": 1}, {"name": "a-v2", "version_no": 2},
			{"name": "a-v3", "version_no": 3, "hidden": 1}, {"name": "a-v4", "version_no": 4, "tags": "Retired"},
		]  # fmt: skip
		self.assertEqual(d.current_version_of(rows), "a-v2")
		self.assertIsNone(d.current_version_of([]))

	def test_group_key_ignores_the_916_sibling(self):
		self.assertEqual(d.group_key({"piece": "PC-1", "name": "PC-1-v2"}), "PC-1")
		self.assertEqual(d.group_key({"legacy_group": "static-e08-916", "piece": None}), "static-e08")
		self.assertEqual(d.group_key({"legacy_group": "static-e08"}), "static-e08")
		self.assertTrue(d.is_used("static-e08-916", ["static-e08"]))
		self.assertTrue(d.is_used("static-e08", ["static-e08"]))
		self.assertFalse(d.is_used("static-e09", ["static-e08"]))


class TestReadyForAds(unittest.TestCase):
	def v(self, **kw):
		base = {"kind": "static", "rating_open": 1, "hidden": 0, "piece": "PC-1", "ad_route": "", "legacy_id": "static-e08-v1",
			"tags": "", "batch_name": "Statics favourites", "batch": "b1"}  # fmt: skip
		base.update(kw)
		return base

	RUN = {"verdict": "RUN", "phase": "final"}

	def test_a_static_with_a_run_open_unused_is_ready(self):
		self.assertTrue(d.is_ready_for_ads(self.v(), self.RUN, []))

	def test_each_condition_alone_blocks(self):
		for kw in (
			{"kind": "video"}, {"kind": "carousel"}, {"rating_open": 0}, {"hidden": 1}, {"ad_route": "feed only"},
			{"ad_route": "hold"}, {"ad_route": "off"}, {"legacy_id": "sr-12"}, {"legacy_id": "STY-3"},
			{"legacy_id": "tpl-1"}, {"legacy_id": "cal-9"}, {"legacy_id": "reel-ft-1"}, {"tags": "x\nreview-screenshot"},
			{"batch_name": "UGC review batch"},
		):  # fmt: skip
			self.assertFalse(d.is_ready_for_ads(self.v(**kw), self.RUN, []), kw)

	def test_the_verdict_must_be_a_run(self):
		for verdict in (None, {"verdict": "FIX"}, {"verdict": "DROP"}, {"verdict": "BLOCKED"}):
			self.assertFalse(d.is_ready_for_ads(self.v(), verdict, []))

	def test_a_used_piece_is_not_ready_and_ads_routes_are(self):
		self.assertFalse(d.is_ready_for_ads(self.v(), self.RUN, ["PC-1"]))
		self.assertTrue(d.is_ready_for_ads(self.v(), self.RUN, ["PC-2"]))
		self.assertTrue(d.is_ready_for_ads(self.v(ad_route="ads + feed"), self.RUN, []))
		self.assertTrue(d.is_ready_for_ads(self.v(ad_route="ad only"), self.RUN, []))
		self.assertFalse(d.is_ready_for_ads(self.v(legacy_group="g-916", piece=None), self.RUN, ["g"]))


class TestRatingStats(unittest.TestCase):
	def test_stats_waiting_and_comments(self):
		rows = [
			{"score": 4, "comment": "Strong", "person": "ali"}, {"score": 5, "comment": " ", "person": "abdelrahman"},
			{"score": 9, "comment": "ignored", "person": "kareem"},
		]  # fmt: skip
		out = d.rating_stats_wire(rows, ["abdelrahman", "ali", "kareem"])
		self.assertEqual(out["n"], 2)
		self.assertEqual(out["avg"], 4.5)
		self.assertEqual(out["sd"], 0.5)
		self.assertEqual(out["distribution"], [0, 0, 0, 1, 1])
		self.assertEqual(out["with_comment"], 1)
		self.assertEqual(out["waiting"], ["kareem"])  # a score outside 1 to 5 is not a rating

	def test_nobody_rated(self):
		out = d.rating_stats_wire([], ["a", "b"])
		self.assertEqual(
			(out["n"], out["avg"], out["sd"], out["distribution"], out["waiting"]),
			(0, 0.0, 0.0, [0] * 5, ["a", "b"]),
		)

	def test_one_rating_has_no_spread(self):
		self.assertEqual(d.rating_stats_wire([{"score": 3, "person": "a"}], [])["sd"], 0.0)


class TestRateQueue(unittest.TestCase):
	def test_versions(self):
		ok = {"is_current": 1, "rating_open": 1, "hidden": 0}
		self.assertTrue(d.is_rateable_version(ok, "In review"))
		self.assertTrue(d.is_rateable_version(ok, "To edit"))
		self.assertFalse(d.is_rateable_version(ok, "Script"))
		self.assertFalse(d.is_rateable_version(ok, "Idea"))
		for kw in ({"is_current": 0}, {"rating_open": 0}, {"hidden": 1}):
			self.assertFalse(d.is_rateable_version({**ok, **kw}, "In review"))

	def test_assets(self):
		a = {"rating_open": 1, "hidden": 0, "kind": "Story frame"}
		self.assertTrue(d.is_rateable_asset(a))
		self.assertFalse(d.is_rateable_asset({**a, "kind": "Kitchen shot"}))
		self.assertFalse(d.is_rateable_asset({**a, "kind": "Template"}))
		self.assertTrue(d.is_rateable_asset({**a, "kind": "Kitchen shot"}, "Kitchen shot"))
		self.assertFalse(d.is_rateable_asset({**a, "hidden": 1}))
		self.assertFalse(d.is_rateable_asset({**a, "rating_open": 0}))
		self.assertFalse(d.is_rateable_asset({**a, "archived": 1}))

	def test_waiting_keeps_order(self):
		self.assertEqual(d.waiting_for_rating(["a", "b", "c"], ["b"]), ["a", "c"])
		self.assertEqual(d.waiting_for_rating([], ["b"]), [])

	def test_library_kind(self):
		self.assertEqual(d.library_kind("Template"), "template")
		self.assertEqual(d.library_kind("Story frame"), "story")
		self.assertEqual(d.library_kind("story"), "story")
		self.assertEqual(d.library_kind("Kitchen shot"), "kitchen")
		self.assertEqual(d.library_kind("video"), "reel")
		self.assertEqual(d.library_kind("carousel"), "carousel")
		self.assertEqual(d.library_kind("static", 3), "carousel")
		self.assertEqual(d.library_kind("static", 1), "static")


class TestPicture(unittest.TestCase):
	def test_the_first_file_wins_then_the_best_reference(self):
		self.assertEqual(d.picture_media(["m1", "m2"]), "m1")
		refs = [
			{"media": "weak-old", "grade": "weak", "creation": "2026-01-01"},
			{"media": "strong-new", "grade": "strong", "creation": "2026-06-01"},
			{"media": "strong-old", "grade": "strong", "creation": "2026-02-01"},
			{"media": "ungraded", "grade": None, "creation": "2025-01-01"},
			{"media": None, "grade": "strong", "creation": "2025-01-01"},
		]
		self.assertEqual(d.picture_media([], refs), "strong-old")
		self.assertEqual(d.picture_media(None, refs[:1]), "weak-old")
		self.assertIsNone(d.picture_media([], refs[3:]))
		self.assertIsNone(d.picture_media(None))


class TestBlocker(unittest.TestCase):
	def post(self, **kw):
		base = {"status": "Draft", "slot_time": datetime(2026, 11, 26, 10), "channel": "Feed reel"}
		base.update(kw)
		return base

	def test_far_cancelled_and_published_posts_are_never_blocked(self):
		piece = {"stage": "In review"}
		self.assertIsNone(
			d.post_blocker(self.post(slot_time=datetime(2026, 11, 28, 10)), piece, NOW)
		)  # 68 h away
		self.assertIsNone(d.post_blocker(self.post(status="Cancelled"), piece, NOW))
		self.assertIsNone(d.post_blocker(self.post(status="Published"), piece, NOW))
		self.assertIsNone(d.post_blocker(self.post(slot_time=None), piece, NOW))

	def test_no_piece_waits_on_ali(self):
		out = d.post_blocker(self.post(), None, NOW)
		self.assertEqual((out["waits_on"], out["level"]), ("ali", "stop"))

	def test_piece_stage_decides_who(self):
		for stage, who in (
			("In review", "abdelrahman"),
			("To shoot", "abdelrahman"),
			("To edit", "claude"),
			("Script", "claude"),
		):
			self.assertEqual(d.post_blocker(self.post(), {"stage": stage}, NOW)["waits_on"], who, stage)
		self.assertIsNone(d.post_blocker(self.post(), {"stage": "Approved"}, NOW))

	def test_level_is_warn_beyond_24_hours(self):
		out = d.post_blocker(self.post(slot_time=datetime(2026, 11, 27, 10)), {"stage": "In review"}, NOW)
		self.assertEqual(out["level"], "warn")
		out = d.post_blocker(self.post(slot_time=datetime(2026, 11, 26, 14)), {"stage": "In review"}, NOW)
		self.assertEqual(out["level"], "stop")  # exactly 24 h

	def test_reel_without_a_video_and_trial_without_a_run(self):
		approved = {"stage": "Approved"}
		self.assertEqual(
			d.post_blocker(self.post(), approved, NOW, has_video_file=False)["waits_on"], "claude"
		)
		self.assertIsNone(
			d.post_blocker(self.post(channel="Feed static"), approved, NOW, has_video_file=False)
		)
		out = d.post_blocker(self.post(channel="Trial reel"), approved, NOW, final_run_ok=False)
		self.assertEqual(out["waits_on"], "claude")
		self.assertIsNone(d.post_blocker(self.post(channel="Feed reel"), approved, NOW, final_run_ok=False))

	def test_a_failed_post_has_nobody_to_wait_on_and_is_no_piece_block(self):
		out = d.post_blocker(self.post(status="Failed"), {"stage": "Scheduled"}, NOW)
		self.assertEqual((out["waits_on"], out["level"]), (None, "stop"))
		self.assertIsNone(d.piece_blocked(out))
		self.assertEqual(
			d.piece_blocked({"waits_on": "ali", "reason": "r", "level": "warn"}),
			{"waits_on": "ali", "reason": "r"},
		)
		self.assertIsNone(d.piece_blocked(None))

	def test_lookahead_is_a_rule(self):
		post = self.post(slot_time=datetime(2026, 11, 28, 10))
		self.assertIsNone(d.post_blocker(post, None, NOW))
		self.assertIsNotNone(d.post_blocker(post, None, NOW, lookahead_h=96))


class TestNextPost(unittest.TestCase):
	def test_earliest_not_cancelled(self):
		posts = [
			{"name": "b", "status": "Draft", "slot_time": "2026-12-02"}, {"name": "a", "status": "Published", "slot_time": "2026-11-01"},
			{"name": "c", "status": "Cancelled", "slot_time": "2026-10-01"}, {"name": "d", "status": "Draft", "slot_time": None},
		]  # fmt: skip
		self.assertEqual(d.next_post_of(posts), "a")
		self.assertIsNone(d.next_post_of([]))
		self.assertIsNone(d.next_post_of(posts[2:]))


class TestCaption(unittest.TestCase):
	def codes(self, text):
		return [p["code"] for p in d.caption_problems(text)]

	def test_a_good_caption(self):
		self.assertEqual(self.codes("اتعاملي مع نفسك بلطف\n#JarzEgypt #Jarz"), [])
		self.assertEqual(self.codes("🍰 مانجا ولا فستق؟ #JarzEgypt"), [])  # an emoji first does not count
		self.assertEqual(self.codes("#Jarz مانجا ولا فستق؟ #JarzEgypt"), [])  # a leading hashtag is skipped

	def test_each_problem(self):
		self.assertEqual(self.codes(""), ["caption"])
		self.assertEqual(self.codes(None), ["caption"])
		self.assertEqual(self.codes("Mango or pistachio? #JarzEgypt"), ["arabic_first"])
		self.assertEqual(self.codes("مانجا ولا فستق؟"), ["jarzegypt"])
		self.assertEqual(self.codes("مانجا #JarzEgypt #a #b #c #d #e"), ["format"])
		self.assertEqual(self.codes("مانجا #JarzEgypt 🍰🍓🍫"), ["format"])
		self.assertEqual(self.codes("english #a #b #c #d #e #f"), ["arabic_first", "jarzegypt", "format"])


if __name__ == "__main__":
	unittest.main()
