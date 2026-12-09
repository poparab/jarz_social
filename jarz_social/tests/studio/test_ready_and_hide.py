"""``exclude_format`` (the Hide stories switch) on the lists and counts, the Ready view and the bot Library guard
(API_CONTRACT 1.7)."""

from __future__ import annotations

import unittest
from datetime import datetime

from jarz_social.api.studio import assets, calendar, inbox, pieces, today
from jarz_social.services.studio import assets as asset_rules
from jarz_social.services.studio import hide
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_matches_shape


class TestParse(unittest.TestCase):
	def test_nothing_hides_nothing(self):
		for value in (None, "", [], "  "):
			self.assertEqual(hide.parse(value), [])

	def test_comma_string_list_and_json(self):
		self.assertEqual(hide.parse("story"), ["story"])
		self.assertEqual(hide.parse("Story, trial"), ["story", "trial"])
		self.assertEqual(hide.parse(["story", "story"]), ["story"])
		self.assertEqual(hide.parse('["story","reel"]'), ["reel", "story"])

	def test_unknown_format_is_refused(self):
		with self.assertRaises(StudioValidationError):
			hide.parse("poster")

	def test_story_takes_the_story_library_kinds_with_it(self):
		self.assertEqual(hide.asset_kinds(["story"]), ["Story frame", "Story photo"])
		self.assertEqual(hide.asset_kinds(["reel"]), [])


class Base(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.site.login(USERS["abdelrahman"], ROLES["abdelrahman"])
		s = self.site
		s.add("Studio Piece", name="PC-S1", title="A story", format="story", stage="Approved", archived=0, parked=None,
			modified=datetime(2026, 11, 24, 10), current_version=None, next_post="SP-S1")  # fmt: skip
		s.add("Studio Piece", name="PC-S2", title="Story in review", format="story", stage="In review", archived=0,
			parked=None, modified=datetime(2026, 11, 24, 11), current_version=None)  # fmt: skip
		s.add("Studio Piece", name="PC-R1", title="A ready static", format="static", stage="Approved", archived=0,
			parked=None, modified=datetime(2026, 11, 24, 12), current_version=None)  # fmt: skip
		s.add("Studio Piece", name="PC-R2", title="Parked approved", format="static", stage="Approved", archived=0,
			parked="not now", modified=datetime(2026, 11, 24, 13), current_version=None)  # fmt: skip
		s.add("Studio Piece", name="PC-R3", title="Archived approved", format="reel", stage="Approved", archived=1,
			parked=None, modified=datetime(2026, 11, 24, 13), current_version=None)  # fmt: skip
		s.add("Social Post", name="SP-S1", studio_piece="PC-S1", studio_channel="Story", status="Scheduled",
			slot_time=datetime(2026, 11, 26, 9), modified=datetime(2026, 11, 24))  # fmt: skip
		s.add("Social Post", name="SP-R1", studio_piece="PC-R1", studio_channel="Feed static", status="Scheduled",
			slot_time=datetime(2026, 11, 27, 19), modified=datetime(2026, 11, 24))  # fmt: skip
		s.add("Social Post", name="SP-FAR", studio_piece="PC-R1", studio_channel="Feed static", status="Scheduled",
			slot_time=datetime(2026, 12, 20, 19), modified=datetime(2026, 11, 24))  # fmt: skip

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def ids(self, out):
		return [p["id"] for p in out["items"]]


class TestHideOnPieces(Base):
	def test_list_leaves_stories_out_and_the_default_keeps_them(self):
		everything = self.ids(self.call(pieces.list, limit=100))
		self.assertIn("PC-S1", everything)
		hidden = self.ids(self.call(pieces.list, limit=100, exclude_format="story"))
		self.assertNotIn("PC-S1", hidden)
		self.assertNotIn("PC-S2", hidden)
		self.assertIn("PC-R1", hidden)

	def test_an_explicit_format_wins_over_the_switch(self):
		got = self.ids(self.call(pieces.list, limit=100, format="story", exclude_format="story"))
		self.assertIn("PC-S1", got)

	def test_a_page_is_full_of_pieces_that_are_shown(self):
		page = self.call(pieces.list, limit=2, exclude_format="story")
		self.assertEqual(len(page["items"]), 2)
		self.assertTrue(all(p["format"] != "story" for p in page["items"]))

	def test_bad_format_is_refused(self):
		self.assertIsNone(self.call(pieces.list, exclude_format="poster"))
		self.assertEqual(self.site.response.get("http_status_code"), 422)

	def test_board_counts_leave_stories_out(self):
		def approved(**kw):
			col = next(c for c in self.call(pieces.board, **kw)["columns"] if c["stage"] == "Approved")
			return col["count"]

		self.assertEqual(approved(), approved(exclude_format="story") + 1)

	def test_this_week_leaves_story_pieces_and_story_posts_out(self):
		self.site.row("Studio Piece", "PC-S1")["due_date"] = datetime(2026, 11, 26).date()
		self.site.row("Studio Piece", "PC-S1")["parked"] = None
		with_stories = self.call(pieces.this_week, week_start="2026-11-25")
		shown = self.call(pieces.this_week, week_start="2026-11-25", exclude_format="story")
		def post_ids(out):
			return [p["id"] for g in out["groups"] for p in g["posts"]]
		def piece_ids(out):
			return [p["id"] for g in out["groups"] for p in g["pieces"]]
		self.assertIn("SP-S1", post_ids(with_stories))
		self.assertNotIn("SP-S1", post_ids(shown))
		self.assertIn("PC-S1", piece_ids(with_stories))
		self.assertNotIn("PC-S1", piece_ids(shown))


class TestReady(Base):
	def test_sections_follow_the_stage_and_leave_parked_and_archived_out(self):
		out = self.call(pieces.ready)
		assert_matches_shape(out, "pieces.ready")
		ready = self.ids(out["ready"])
		self.assertIn("PC-R1", ready)
		self.assertIn("PC-S1", ready)
		self.assertNotIn("PC-R2", ready)
		self.assertNotIn("PC-R3", ready)
		self.assertEqual(out["ready"]["count"], len(ready))
		self.assertIn("PC-S2", self.ids(out["waiting"]))

	def test_hide_stories_leaves_them_out_of_every_section_and_count(self):
		out = self.call(pieces.ready, exclude_format="story")
		self.assertNotIn("PC-S1", self.ids(out["ready"]))
		self.assertNotIn("PC-S2", self.ids(out["waiting"]))
		self.assertNotIn("SP-S1", self.ids(out["next14"]))
		self.assertIn("SP-R1", self.ids(out["next14"]))
		self.assertEqual(out["exclude_format"], ["story"])
		whole = self.call(pieces.ready)
		self.assertEqual(whole["ready"]["count"], out["ready"]["count"] + 1)

	def test_next_14_days_stops_at_14_days(self):
		out = self.call(pieces.ready)
		self.assertNotIn("SP-FAR", self.ids(out["next14"]))
		self.assertEqual((out["from"], out["to"]), ("2026-11-25", "2026-12-09"))

	def test_counts_only_drops_the_items_and_keeps_the_numbers(self):
		full = self.call(pieces.ready, exclude_format="story")
		light = self.call(pieces.ready, exclude_format="story", counts_only=True)
		self.assertEqual(light["ready"]["items"], [])
		for key in ("ready", "waiting", "next14"):
			self.assertEqual(light[key]["count"], full[key]["count"])

	def test_a_moderator_may_not_read_it(self):
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.assertIsNone(self.call(pieces.ready))


class TestHideOnCalendarAndInbox(Base):
	def test_calendar_range_leaves_story_posts_out(self):
		kw = dict(from_date="2026-11-24", to_date="2026-11-30")
		self.assertIn("SP-S1", self.ids({"items": self.call(calendar.range, **kw)["posts"]}))
		out = self.call(calendar.range, exclude_format="story", **kw)
		self.assertNotIn("SP-S1", [p["id"] for p in out["posts"]])
		self.assertIn("SP-R1", [p["id"] for p in out["posts"]])

	def test_inbox_counts_leave_story_pieces_in_review_out(self):
		before = self.call(inbox.counts)["to_approve"]
		after = self.call(inbox.counts, exclude_format="story")["to_approve"]
		self.assertLessEqual(after, before)

	def test_today_accepts_the_switch(self):
		self.assertIsNotNone(self.call(today.get, exclude_format="story"))


class TestAssetsList(Base):
	def setUp(self):
		super().setUp()
		for name, kind, status in (
			("AST-T1", "Story frame", "New"), ("AST-T2", "Story photo", "New"), ("AST-T3", "Old creative", "New"),
			("AST-T4", "Photo", "Retired"), ("AST-T5", "Clip", "Used"), ("AST-T6", "Clip", "New"),
		):  # fmt: skip
			self.site.add("Studio Asset", name=name, title=name, kind=kind, status=status, media=None, hidden=0,
				archived=0, used_count=1 if status == "Used" else 0, rating_open=0, modified=datetime(2026, 11, 24))  # fmt: skip

	def names(self, **kw):
		return sorted(a["id"] for a in self.call(assets.list, limit=100, **kw)["items"] if a["id"].startswith("AST-T"))

	def test_hide_stories_leaves_the_two_story_kinds_out(self):
		self.assertEqual(self.names(exclude_format="story"), ["AST-T3", "AST-T4", "AST-T5", "AST-T6"])

	def test_exclude_kind_and_status(self):
		self.assertEqual(self.names(exclude_kind="Old creative", exclude_status="Retired,Skipped"),
			["AST-T1", "AST-T2", "AST-T5", "AST-T6"])  # fmt: skip

	def test_used_and_not_used(self):
		self.assertEqual(self.names(used=True), ["AST-T5"])
		self.assertEqual(self.names(used=False), ["AST-T1", "AST-T2", "AST-T3", "AST-T4", "AST-T6"])

	def test_a_kind_asked_for_by_name_still_shows(self):
		self.assertEqual(self.names(kind="Old creative", exclude_kind="Old creative"), ["AST-T3"])


class TestBotLibraryGuard(unittest.TestCase):
	def test_who_is_a_bot(self):
		self.assertTrue(asset_rules.is_bot("studio-bot", ()))
		self.assertTrue(asset_rules.is_bot("Marketing-Claude@orderjarz.com", ["Studio Creator"]))
		self.assertTrue(asset_rules.is_bot("whoever@x.test", ["Studio Service"]))
		self.assertFalse(asset_rules.is_bot("reem@x.test", ["Studio Creator"]))
		self.assertFalse(asset_rules.is_bot("founder@x.test", ["Studio Founder", "System Manager"]))
		self.assertFalse(asset_rules.is_bot("Administrator", ["Studio Service", "System Manager"]))

	def test_a_bot_may_not_file_a_finished_creative(self):
		for kind in ("Photo", "Template", "Old creative"):
			errors = asset_rules.bot_finished_errors({"kind": kind, "tags": ""}, "studio-bot", ())
			self.assertEqual(errors, [asset_rules.FINISHED_MESSAGE])

	def test_the_raw_tag_opens_it(self):
		for tags in ("raw", "jar\nRaw", " raw , jar", ["raw"]):
			self.assertEqual(asset_rules.bot_finished_errors({"kind": "Photo", "tags": tags}, "studio-bot", ()), [])
		self.assertTrue(asset_rules.bot_finished_errors({"kind": "Photo", "tags": "rawr"}, "studio-bot", ()))

	def test_other_kinds_and_people_are_not_touched(self):
		self.assertEqual(asset_rules.bot_finished_errors({"kind": "Clip", "tags": ""}, "studio-bot", ()), [])
		self.assertEqual(asset_rules.bot_finished_errors({"kind": "Photo", "tags": ""}, "reem@x.test", ["Studio Creator"]), [])

	def test_the_message_is_the_one_he_asked_for(self):
		self.assertEqual(
			asset_rules.FINISHED_MESSAGE,
			"A finished static or carousel goes in as a piece version (pieces.add then versions.add), not as a Library file. "
			"For a raw photo, add the tag raw.",
		)


if __name__ == "__main__":
	unittest.main()
