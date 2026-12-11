"""calendar.range, calendar.post_get, inbox.counts, inbox.to_rate (API_CONTRACT 3.7 and 3.3, read side)."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from jarz_social.api.studio import calendar, inbox
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

M = lambda n: f"MED-{n:09d}"  # noqa: E731


class Base(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site

	def login(self, who):
		self.site.login(USERS[who], ROLES[who])

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)


class TestRange(Base):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Moment", name="MOM-1", kind="launch", title="Mango relaunch", effective_date=date(2026, 11, 26),
			date=date(2026, 11, 26), archived=0, modified=datetime(2026, 11, 20))  # fmt: skip
		s.add("Studio Moment", name="MOM-2", kind="launch", title="Later", effective_date=date(2027, 1, 5), archived=0,
			modified=datetime(2026, 11, 20))  # fmt: skip
		s.add("Studio Shoot", name="SHOOT-6", title="Home set", shoot_date=date(2026, 11, 26), shoot_time="11:00:00",
			status="Prep", archived=0, modified=datetime(2026, 11, 20))  # fmt: skip
		s.add("Studio Shot", name="SHOT-1", shoot="SHOOT-6", what="Spoon", done=1, archived=0)
		s.add("Studio Shot", name="SHOT-2", shoot="SHOOT-6", what="Jar", done=0, archived=0)
		s.add("Studio Round", name="R3", round_code="R3", title="Test round R3", launch_date=date(2026, 11, 21), archived=0,
			modified=datetime(2026, 11, 20))  # fmt: skip
		s.add(
			"Studio Round",
			name="R9",
			round_code="R9",
			launch_date=date(2026, 10, 1),
			archived=0,
			modified=datetime(2026, 11, 20),
		)
		s.add("Studio Ad", name="AD-1", round="R3", archived=0)
		s.add("Studio Ad", name="AD-2", round="R3", archived=0)
		s.add("Studio Task", name="TASK-1", kind="todo", text="Send the jar counts", assignee="ali", due=date(2026, 11, 25),
			due_time="15:00:00", done=0, skipped=0, archived=0, sort_order=1, modified=datetime(2026, 11, 24))  # fmt: skip

	def rng(self, **kw):
		args = {"from": "2026-11-21", "to": "2026-11-28"}
		args.update(kw)
		return self.call(calendar.range, **args)

	def test_the_window_holds_posts_moments_shoots_rounds_and_tasks(self):
		out = self.rng()
		assert_matches_shape(out, "calendar.range")
		self.assertEqual((out["from"], out["to"]), ("2026-11-21", "2026-11-28"))
		self.assertEqual([p["id"] for p in out["posts"]], ["SP-2026-00224"])  # SP-00218 is on 1 December
		self.assertEqual([m["id"] for m in out["moments"]], ["MOM-1"])
		self.assertEqual(
			out["shoots"],
			[
				{
					"id": "SHOOT-6",
					"title": "Home set",
					"shoot_date": "2026-11-26",
					"shoot_time": "11:00",
					"status": "Prep",
					"n_shots": 2,
					"n_done": 1,
				}
			],
		)
		self.assertEqual(
			out["rounds"],
			[
				{
					"code": "R3",
					"title": "Test round R3",
					"launch_date": "2026-11-21",
					"d4_date": "2026-11-24",
					"d7_date": "2026-11-28",
					"n_ads": 2,
				}
			],
		)
		self.assertEqual([t["id"] for t in out["tasks"]], ["TASK-1"])
		self.assertEqual(out["tasks"][0]["actions"], ["tick", "skip", "edit"])
		self.assertEqual(out["deleted"], [])
		self.assertEqual(out["posts"][0]["thumb"]["id"], M(184))

	def test_a_round_shows_when_only_its_read_day_is_in_the_window(self):
		out = self.rng(**{"from": "2026-11-27", "to": "2026-11-30"})
		self.assertEqual([r["code"] for r in out["rounds"]], ["R3"])  # launched on the 21st, d7 is the 28th
		out = self.rng(**{"from": "2026-11-29", "to": "2026-11-30"})
		self.assertEqual([r["code"] for r in out["rounds"]], [])

	def test_channel_status_and_assignee_filters(self):
		self.site.row("Social Post", "SP-2026-00224")["assignee"] = "ali"
		self.assertEqual(len(self.rng(channel="Feed reel")["posts"]), 1)
		self.assertEqual(len(self.rng(channel="Story")["posts"]), 0)
		self.assertEqual(len(self.rng(status="Published")["posts"]), 0)
		self.assertEqual(len(self.rng(assignee="ali")["posts"]), 1)
		self.assertEqual(len(self.rng(assignee="kareem")["posts"]), 0)
		self.site.row("Social Post", "SP-2026-00224")["assignee_team"] = "claude"
		self.assertEqual(len(self.rng(assignee="claude")["posts"]), 1)

	def test_a_post_that_cannot_go_out_says_who_holds_it(self):
		self.site.row("Social Post", "SP-2026-00224")["slot_time"] = datetime(2026, 11, 26, 10)
		post = self.rng()["posts"][0]
		self.assertEqual((post["waits_on"], post["level"]), ("abdelrahman", "stop"))
		self.site.row("Social Post", "SP-2026-00224")["slot_time"] = datetime(2026, 11, 27, 10)
		post = self.rng()["posts"][0]
		self.assertEqual((post["waits_on"], post["level"]), ("abdelrahman", "warn"))

	def test_modified_since_returns_only_changes_and_the_deleted_ids(self):
		self.site.row("Social Post", "SP-2026-00224")["modified"] = datetime(2026, 11, 25, 9)
		self.site.add(
			"Deleted Document",
			name="DD-1",
			deleted_doctype="Social Post",
			deleted_name="SP-OLD",
			creation=datetime(2026, 11, 25, 10),
		)
		out = self.rng(modified_since="2026-11-25T08:00:00+02:00")
		assert_matches_shape(out, "calendar.range")
		self.assertEqual([p["id"] for p in out["posts"]], ["SP-2026-00224"])
		self.assertEqual(out["moments"], [])
		self.assertEqual(out["tasks"], [])
		self.assertEqual(out["deleted"], ["SP-OLD"])
		later = self.rng(modified_since="2026-11-25T12:00:00+02:00")
		self.assertEqual((later["posts"], later["deleted"]), ([], []))

	def test_an_archived_moment_leaves_as_a_deleted_id(self):
		self.site.row("Studio Moment", "MOM-1").update(archived=1, modified=datetime(2026, 11, 25, 9))
		out = self.rng(modified_since="2026-11-25T08:00:00+02:00")
		self.assertEqual((out["moments"], out["deleted"]), ([], ["MOM-1"]))
		self.assertEqual(self.rng()["moments"], [])

	def test_validation_and_roles(self):
		self.refused("VALIDATION", calendar.range, **{"from": "2026-11-28", "to": "2026-11-21"})
		self.assertEqual(self.site.error["error"]["field"], "to")
		self.refused("VALIDATION", calendar.range, **{"from": "2026-01-01", "to": "2026-06-01"})
		self.refused("VALIDATION", calendar.range, **{"from": "soon", "to": "2026-06-01"})
		self.assertEqual(self.site.error["error"]["field"], "from_date")
		self.assertIsNotNone(
			self.rng(**{"from": "2026-11-01", "to": "2027-01-31"})
		)  # exactly 91 days is fine
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(calendar.range, **{"from": "2026-11-21", "to": "2026-11-28"}))  # v1.1: the script user reads
		self.login("kareem")
		self.assertIsNotNone(self.rng())


class TestPostGet(Base):
	def test_a_post_with_files_caption_and_actions(self):
		out = self.call(calendar.post_get, post_id="SP-2026-00218")
		assert_matches_shape(out, "calendar.post_get")
		self.assertEqual([f["id"] for f in out["files"]], [M(170), M(177)])
		self.assertEqual(out["version"]["id"], "PC-00163-v2")
		self.assertTrue(out["version"]["awaiting_review"])
		self.assertEqual(out["caption_problems"], [])
		self.assertEqual(out["title"], "#3 Thank you, me")
		self.assertEqual(out["actions"], ["edit", "move", "wont_post", "set_caption"])
		self.assertEqual((out["reads"], out["frames"]), ([], []))
		codes = [k["code"] for k in out["checks"]]  # what approval.publishable says: not approved yet, gate rows
		self.assertIn("not_approved", codes)
		self.assertNotIn("shadow_mode", codes)
		self.assertTrue(all(k["severity"] == "block" for k in out["checks"]))

	def test_caption_problems_are_listed(self):
		self.site.row("Social Post", "SP-2026-00218")["caption"] = "Hello #a #b #c #d #e #f"
		out = self.call(calendar.post_get, post_id="SP-2026-00218")
		assert_matches_shape(out, "calendar.post_get")
		self.assertEqual(
			[p["code"] for p in out["caption_problems"]], ["arabic_first", "jarzegypt", "format"]
		)

	def test_files_fall_back_to_the_version_files(self):
		self.site.tables["Post Asset"] = []
		out = self.call(calendar.post_get, post_id="SP-2026-00218")
		self.assertEqual([f["id"] for f in out["files"]], [M(170), M(177)])

	def test_a_story_post_carries_frames(self):
		s = self.site
		s.add("Studio Version", name="PC-00003-v1", piece="PC-00003", version_no=1, kind="story", is_current=1, rating_open=1,
			hidden=0, creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 22))  # fmt: skip
		s.add(
			"Studio Version Frame",
			name="FR-1",
			parent="PC-00003-v1",
			parenttype="Studio Version",
			asset="AST-2",
			idx=1,
			status="posted",
		)
		s.add("Social Post", name="SP-ST", studio_piece="PC-00003", studio_version="PC-00003-v1", studio_channel="Story",
			slot_time=datetime(2026, 11, 26, 9), status="Scheduled", posting_mode="By hand", modified=datetime(2026, 11, 24))  # fmt: skip
		out = self.call(calendar.post_get, post_id="SP-ST")
		assert_matches_shape(out, "calendar.post_get")
		self.assertEqual((out["files"], [f["asset"]["id"] for f in out["frames"]]), ([], ["AST-2"]))
		self.assertEqual(
			out["actions"], ["edit", "move", "wont_post", "mark_posted", "set_caption", "frame_set"]
		)
		self.login("reem")
		self.assertEqual(
			self.call(calendar.post_get, post_id="SP-ST")["actions"],
			["wont_post", "mark_posted", "frame_set"],
		)

	def test_a_published_reel_shows_its_72h_read(self):
		s = self.site
		s.row("Social Post", "SP-2026-00224").update(
			status="Published", published_at=datetime(2026, 11, 20, 20), ig_permalink="https://ig.test/p/1"
		)
		s.add("Post Results", name="PR-1", social_post="SP-2026-00224", age_bucket="72h", reach=1200, views=3400, hold3_pct=42.5,
			avg_watch_time_ms=7500, source="hand", entered_by="ali", pulled_at=datetime(2026, 11, 24, 9))  # fmt: skip
		out = self.call(calendar.post_get, post_id="SP-2026-00224")
		assert_matches_shape(out, "calendar.post_get")
		read = out["reads"][0]
		self.assertEqual(
			(read["bucket"], read["opens_on"], read["filed"], read["due"]), ("72h", "2026-11-23", True, False)
		)
		self.assertEqual(
			(read["reach"], read["hold3_pct"], read["avg_watch_s"], read["missing"]),
			(1200, 42.5, 7.5, ["sends"]),
		)
		self.assertEqual(out["permalink"], "https://ig.test/p/1")
		self.assertEqual(out["posted_at"], "2026-11-20T20:00:00+02:00")
		s.tables["Post Results"] = []
		unfiled = self.call(calendar.post_get, post_id="SP-2026-00224")["reads"][0]
		self.assertEqual((unfiled["filed"], unfiled["due"], unfiled["reach"]), (False, True, None))

	def test_not_found_for_unknown_and_for_plain_posts(self):
		self.refused("NOT_FOUND", calendar.post_get, post_id="SP-NOPE")
		self.site.add(
			"Social Post",
			name="SP-OLD",
			slot_time=datetime(2026, 11, 26),
			status="Draft",
			modified=datetime(2026, 11, 1),
		)
		self.refused("NOT_FOUND", calendar.post_get, post_id="SP-OLD")

	def test_the_bot_may_read_a_post(self):
		self.site.login("bot@jarz.test", ["Studio Service"])
		out = self.call(calendar.post_get, post_id="SP-2026-00218")
		self.assertEqual(out["actions"], [])


class TestInbox(Base):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Decision", name="DEC-1", status="Open")
		s.add("Studio Decision", name="DEC-2", status="Answered")
		for i in range(3):
			s.add("Studio Idea", name=f"IDEA-{i}", status="Open" if i < 2 else "Kept")
		s.add("Notification Log", name="nl1", for_user=USERS["ali"], read=0, studio_event="studio_assigned")
		s.add("Notification Log", name="nl2", for_user=USERS["ali"], read=1, studio_event="studio_assigned")
		s.add("Notification Log", name="nl3", for_user=USERS["ali"], read=0, studio_event=None)

	def test_the_founder_sees_everything(self):
		self.login("abdelrahman")
		out = self.call(inbox.counts)
		assert_matches_shape(out, "inbox.counts")
		# to_rate: the founder rated PC-00163-v2; PC-00188-v1 and the three rateable assets wait (a kitchen shot never counts)
		self.assertEqual(
			out,
			{
				"to_approve": 2,
				"decisions": 1,
				"ideas": 2,
				"to_rate": 4,
				"unread_notifications": 0,
				"total": 5,
				"waiting_for_me": 5,
				"rate_open": 4,
			},
		)

	def test_everyone_else_gets_zeros_for_the_founder_lists(self):
		out = self.call(inbox.counts)
		assert_matches_shape(out, "inbox.counts")
		self.assertEqual(
			out,
			{
				"to_approve": 0,
				"decisions": 0,
				"ideas": 0,
				"to_rate": 4,
				"unread_notifications": 1,
				"total": 0,
				"waiting_for_me": 0,
				"rate_open": 4,
			},
		)

	def test_to_rate_lists_versions_and_assets_newest_first(self):
		out = self.call(inbox.to_rate)
		assert_matches_shape(out, "inbox.to_rate")
		self.assertEqual(
			[(i["target_type"], (i["version"] or i["asset"])["id"]) for i in out["items"]],
			[("version", "PC-00188-v1"), ("asset", "AST-2"), ("asset", "AST-3"), ("asset", "AST-4")],
		)
		card = out["items"][0]
		self.assertEqual(card["piece"]["id"], "PC-00188")
		self.assertIsNone(card["asset"])
		self.assertEqual(card["version"]["actions"], ["rate", "comment", "edit_meta"])
		self.assertIsNone(out["items"][1]["version"])
		self.assertIsNone(out["items"][1]["piece"])
		self.assertIsNone(out["items"][1]["asset"]["consent"])
		consent = out["items"][2]["asset"]["consent"]
		self.assertEqual((consent["status"], consent["paid_ok"]), ("Asked", False))
		self.assertEqual(out["items"][1]["asset"]["uploaded_by"]["key"], "reem")

	def test_kind_filter_and_paging_cover_every_card_once(self):
		self.assertEqual(
			[i["target_type"] for i in self.call(inbox.to_rate, kind="version")["items"]], ["version"]
		)
		self.assertEqual(len(self.call(inbox.to_rate, kind="asset")["items"]), 3)
		seen, after = [], None
		for _ in range(6):
			page = self.call(inbox.to_rate, limit=1, after=after)
			assert_matches_shape(page, "inbox.to_rate")
			seen += [(i["version"] or i["asset"])["id"] for i in page["items"]]
			after = page["next"]
			if not after:
				break
		self.assertEqual(seen, ["PC-00188-v1", "AST-2", "AST-3", "AST-4"])
		self.refused("VALIDATION", inbox.to_rate, kind="gif")
		self.refused("VALIDATION", inbox.to_rate, after="not-a-cursor")

	def test_what_i_rated_leaves_my_queue_and_hidden_or_early_pieces_never_enter(self):
		self.site.add("Studio Rating", name="PC-00188-v1::ali", version="PC-00188-v1", person="ali", score=4)
		self.site.add("Studio Rating", name="AST-2::ali", asset="AST-2", person="ali", score=3)
		ids = [(i["version"] or i["asset"])["id"] for i in self.call(inbox.to_rate)["items"]]
		self.assertEqual(ids, ["AST-3", "AST-4"])
		self.site.row("Studio Asset", "AST-3")["hidden"] = 1
		self.site.row("Studio Asset", "AST-4")["rating_open"] = 0
		self.assertEqual(self.call(inbox.to_rate)["items"], [])

	def test_versions_lead_old_creatives_trail_and_file_less_assets_never_enter(self):
		# The import stamps old creatives with the import day: newer than every version, still last in the queue.
		self.site.add("Studio Asset", name="AST-8", title="Old static", kind="Old creative", media="MED-000000121",
			rating_open=1, hidden=0, archived=0, status="New", creation=datetime(2026, 11, 25, 4, 53))  # fmt: skip
		self.site.add("Studio Asset", name="AST-9", title="Old static, no file", kind="Old creative", media=None,
			rating_open=1, hidden=0, archived=0, status="New", creation=datetime(2026, 11, 25, 4, 54))  # fmt: skip
		ids = [(i["version"] or i["asset"])["id"] for i in self.call(inbox.to_rate)["items"]]
		self.assertEqual(ids, ["PC-00188-v1", "AST-2", "AST-3", "AST-4", "AST-8"])
		seen, after = [], None
		for _ in range(8):
			page = self.call(inbox.to_rate, limit=2, after=after)
			seen += [(i["version"] or i["asset"])["id"] for i in page["items"]]
			after = page["next"]
			if not after:
				break
		self.assertEqual(seen, ids)
		self.assertEqual(self.call(inbox.counts)["to_rate"], 5)

	def test_a_version_of_a_piece_still_at_script_is_not_rateable(self):
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Script"
		kinds = [i["target_type"] for i in self.call(inbox.to_rate)["items"]]
		self.assertEqual(kinds, ["asset", "asset", "asset"])

	def test_roles(self):
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", inbox.counts)
		self.refused("NOT_PERMITTED", inbox.to_rate)
		self.login("reem")
		self.assertIsNotNone(self.call(inbox.counts))
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.refused("NOT_PERMITTED", inbox.counts)


if __name__ == "__main__":
	unittest.main()
