"""calendar.drift, calendar.ready_to_post, calendar.actual_match, calendar.actual_ignore, calendar.checks and the
union in calendar.post_get.checks (API_CONTRACT 3.7). It is Wednesday 25 November 2026, 14:00 in Cairo."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import calendar
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

REQ = iter(f"dr-{i:04d}" for i in range(1, 10000))


class Base(unittest.TestCase):
	def setUp(self):
		p = mock.patch.object(frappe, "flags", SimpleNamespace(), create=True)
		p.start()
		self.addCleanup(p.stop)
		self.w = World(self)
		self.site = self.w.site
		self.login("ali")

	def login(self, who, mode="Live"):
		self.site.login(USERS[who], ROLES[who], mode)

	def call(self, fn, **kw):
		if fn.__name__ in ("actual_match", "actual_ignore") and "request_id" not in kw:
			kw["request_id"] = next(REQ)
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)
		return self.site.error["error"]

	def post(self, name, slot, status="Scheduled", channel="Feed reel", **kw):
		return self.site.add("Social Post", name=name, studio_piece="PC-00188", studio_version="PC-00188-v1", studio_channel=channel, slot_time=slot, status=status, posting_mode="By system", title=name, modified=datetime(2026, 11, 24, 9), **kw)  # fmt: skip

	def actual(self, ext, posted_at, post=None, match=None, platform="instagram", kind="reel", **kw):
		return self.site.add("Studio Actual", name=f"{platform}:{ext}", platform=platform, kind=kind, ext_id=ext, posted_at=posted_at, post=post, match=match, synced_at=posted_at, caption="x", **kw)  # fmt: skip

	def ids(self, items):
		return [i["post"]["id"] for i in items]


class TestDrift(Base):
	def test_a_planned_post_is_missing_when_its_slot_is_180_minutes_gone(self):
		self.post("SP-A", datetime(2026, 11, 25, 10, 59))  # 13:59: gone
		self.post("SP-B", datetime(2026, 11, 25, 11, 0))  # 14:00 exactly: not yet
		self.post("SP-C", datetime(2026, 11, 24, 20, 0), status="Failed")
		self.post("SP-D", datetime(2026, 11, 24, 20, 0), status="Published")
		self.post("SP-E", datetime(2026, 11, 24, 20, 0), status="Cancelled")
		self.post("SP-F", datetime(2026, 11, 10, 20, 0))  # before the window
		out = self.call(calendar.drift)
		assert_matches_shape(out, "calendar.drift")
		self.assertEqual(self.ids(out["missing"]), ["SP-C", "SP-A"])
		self.assertEqual(out["counts"], {"missing": 2, "unplanned": 0, "late": 0, "closed": 0})
		self.assertEqual((out["days"], out["missing"][0]["actual"], out["missing"][0]["minutes_late"]), (7, None, None))

	def test_the_missing_threshold_is_a_rule(self):
		self.post("SP-B", datetime(2026, 11, 25, 12, 59))
		self.assertEqual(self.call(calendar.drift)["missing"], [])  # the seeded 180 minutes
		self.site.add("Studio Rule", name="drift_missing_min", rule_key="drift_missing_min", unit="minutes", default_value=60)
		from jarz_social.services.studio import rules

		rules.clear_cache()
		self.assertEqual(self.ids(self.call(calendar.drift)["missing"]), ["SP-B"])

	def test_a_pinned_post_is_late_by_its_moments_day(self):
		self.site.add("Studio Moment", name="MOM-X", kind="hero_window", title="Push", effective_date=date(2026, 11, 20), date=date(2026, 11, 20), archived=0)
		self.post("SP-P", datetime(2026, 11, 28, 20, 0), moment="MOM-X", moment_offset_days=0)
		self.assertEqual(self.ids(self.call(calendar.drift)["missing"]), ["SP-P"])

	def test_unplanned_actuals_are_the_ones_with_no_post_not_ignored_in_the_window(self):
		self.actual("1", datetime(2026, 11, 24, 21, 0))
		self.actual("2", datetime(2026, 11, 18, 21, 0))  # day 7 back: in
		self.actual("3", datetime(2026, 11, 17, 21, 0))  # before the window
		self.actual("4", datetime(2026, 11, 24, 21, 0), match="ignored")
		out = self.call(calendar.drift)
		self.assertEqual(sorted(a["id"] for a in out["unplanned"]), ["instagram:1", "instagram:2"])
		self.assertEqual(out["counts"]["unplanned"], 2)
		assert_matches_shape(out, "calendar.drift")

	def test_late_is_more_than_120_minutes_off_the_slot_closed_is_matched_automatically(self):
		self.post("SP-L", datetime(2026, 11, 23, 20, 0), status="Published")
		self.post("SP-OK", datetime(2026, 11, 23, 20, 0), status="Published")
		self.actual("late", datetime(2026, 11, 23, 22, 1), post="SP-L", match="hand")
		self.actual("edge", datetime(2026, 11, 23, 22, 0), post="SP-OK", match="hand")
		self.actual("auto", datetime(2026, 11, 23, 20, 10), post="SP-OK", match="auto")
		out = self.call(calendar.drift)
		assert_matches_shape(out, "calendar.drift")
		self.assertEqual([(i["post"]["id"], i["minutes_late"]) for i in out["late"]], [("SP-L", 121)])
		self.assertEqual([(i["post"]["id"], i["actual"]["id"], i["minutes_late"]) for i in out["closed"]], [("SP-OK", "instagram:auto", 10)])
		self.assertEqual(out["counts"], {"missing": 0, "unplanned": 0, "late": 1, "closed": 1})

	def test_days_is_a_window_of_one_to_ninety(self):
		self.post("SP-F", datetime(2026, 11, 10, 20, 0))
		self.assertEqual(self.call(calendar.drift, days=30)["days"], 30)
		self.assertEqual(self.ids(self.call(calendar.drift, days=30)["missing"]), ["SP-F"])
		for bad in (0, 91, "x"):
			self.assertEqual(self.refused("VALIDATION", calendar.drift, days=bad)["field"], "days")

	def test_creators_see_their_team_and_the_story_lead_only_stories(self):
		self.post("SP-A", datetime(2026, 11, 24, 20, 0), assignee_team="creators")
		self.post("SP-B", datetime(2026, 11, 24, 20, 0), assignee_team="claude")
		self.post("SP-S", datetime(2026, 11, 24, 10, 0), channel="Story", assignee_team="claude")
		self.actual("u", datetime(2026, 11, 24, 21, 0), kind="reel")
		self.actual("us", datetime(2026, 11, 24, 21, 0), kind="story")
		self.login("kareem")
		self.assertEqual(self.ids(self.call(calendar.drift)["missing"]), ["SP-A"])
		self.login("reem")
		out = self.call(calendar.drift)
		self.assertEqual(self.ids(out["missing"]), ["SP-S"])
		self.assertEqual([a["kind"] for a in out["unplanned"]], ["story"])
		self.login("abdelrahman")
		self.assertEqual(len(self.call(calendar.drift)["missing"]), 3 + 0)  # the three above, plus nothing else open in the past

	def test_every_role_including_the_bot_may_read(self):
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			self.login(who)
			self.assertIsNotNone(self.call(calendar.drift))
		self.login("abdelrahman")
		everything = self.call(calendar.drift)["counts"]
		self.site.login("studio-bot@jarz.test", ["Studio Service"])
		self.assertEqual(self.call(calendar.drift)["counts"], everything)  # the script user sees every post, not a team's


class TestReadyToPost(Base):
	def setUp(self):
		super().setUp()
		s = self.site
		s.row("Studio Version", "PC-00163-v2")["review_outcome"] = "Approved"
		self.p = s.row("Social Post", "SP-2026-00218")
		self.p.update(status="Scheduled", slot_time=datetime(2026, 11, 25, 14, 30), assignee="abdelrahman")
		self.login("abdelrahman")

	def test_a_by_hand_post_due_within_the_hour_is_listed_with_its_files_and_caption(self):
		out = self.call(calendar.ready_to_post)
		assert_matches_shape(out, "calendar.ready_to_post")
		(item,) = out["items"]
		self.assertEqual((item["post"]["id"], item["due_in_min"], item["route"]), ("SP-2026-00218", 30, "/calendar/post/SP-2026-00218"))
		self.assertEqual([f["id"] for f in item["files"]], ["MED-000000170", "MED-000000177"])
		self.assertEqual(item["actions"], ["mark_posted", "wont_post"])
		self.assertTrue(item["caption"].endswith("#JarzEgypt"))
		self.assertEqual(item["post_how"], "Save the files.")
		self.assertIsNone(out["next"])

	def test_a_hand_post_with_no_poster_is_the_founders_list_not_the_leads(self):
		self.p.update(assignee=None, assignee_team=None)  # the importer's state for a static the old plan gave to Claude
		self.assertEqual([i["post"]["id"] for i in self.call(calendar.ready_to_post)["items"]], ["SP-2026-00218"])
		self.login("ali")
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])

	def test_the_hour_is_the_edge_and_an_overdue_post_stays_until_it_is_posted(self):
		for slot, listed in ((datetime(2026, 11, 25, 15, 0), True), (datetime(2026, 11, 25, 15, 1), False), (datetime(2026, 11, 24, 9, 0), True)):
			self.p["slot_time"] = slot
			self.assertEqual(len(self.call(calendar.ready_to_post)["items"]), 1 if listed else 0, slot)
		self.p["slot_time"] = datetime(2026, 11, 24, 9, 0)
		self.assertLess(self.call(calendar.ready_to_post)["items"][0]["due_in_min"], 0)
		self.p["status"] = "Published"
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])

	def test_only_scheduled_or_checked_with_an_approved_version_by_hand(self):
		self.p["status"] = "Draft"
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])
		self.p["status"] = "Checked"
		self.assertEqual(len(self.call(calendar.ready_to_post)["items"]), 1)
		self.site.row("Studio Version", "PC-00163-v2")["review_outcome"] = None
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])
		self.p.update(status="Scheduled", posting_mode="By system")
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])

	def test_my_list_by_default_and_a_persons_list_for_the_founder_and_lead(self):
		self.p["assignee"] = "ali"
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])
		self.assertEqual(len(self.call(calendar.ready_to_post, assignee="ali")["items"]), 1)
		self.p["assignee"] = None  # nobody owns a static: it is the founder's
		self.assertEqual(len(self.call(calendar.ready_to_post)["items"]), 1)
		self.login("ali")
		self.assertEqual(self.call(calendar.ready_to_post)["items"], [])
		self.assertEqual(len(self.call(calendar.ready_to_post, assignee="ali")["items"]), 0)

	def test_the_story_lead_sees_story_posts_only_and_not_other_peoples_lists(self):
		s = self.site
		s.add("Studio Version", name="PC-00003-v1", piece="PC-00003", version_no=1, kind="story", is_current=1, rating_open=1, hidden=0, locked=0)
		s.add("Studio Version Frame", name="FR-1", parent="PC-00003-v1", parenttype="Studio Version", asset="AST-2", idx=1)
		s.add("Social Post", name="SP-STORY", studio_piece="PC-00003", studio_version="PC-00003-v1", studio_channel="Story", slot_time=datetime(2026, 11, 25, 10), status="Scheduled", posting_mode="By hand", title="Story set")  # fmt: skip
		self.login("reem")
		out = self.call(calendar.ready_to_post)
		self.assertEqual([i["post"]["id"] for i in out["items"]], ["SP-STORY"])
		self.assertEqual([f["position"] for f in out["items"][0]["frames"]], [1])
		self.assertEqual(out["items"][0]["actions"], ["mark_posted", "wont_post", "frame_set"])
		self.refused("NOT_PERMITTED", calendar.ready_to_post, assignee="abdelrahman")

	def test_paging_walks_every_post_once(self):
		for i in range(4):
			self.site.add("Social Post", name=f"SP-H{i}", studio_piece="PC-00163", studio_version="PC-00163-v2", studio_channel="Feed carousel", slot_time=datetime(2026, 11, 25, 9 + i), status="Scheduled", posting_mode="By hand", title=f"H{i}", assignee="abdelrahman")  # fmt: skip
		seen, after = [], None
		while True:
			out = self.call(calendar.ready_to_post, limit=2, after=after)
			seen += [i["post"]["id"] for i in out["items"]]
			after = out["next"]
			if not after:
				break
		self.assertEqual(seen, ["SP-H0", "SP-H1", "SP-H2", "SP-H3", "SP-2026-00218"])

	def test_roles_creators_and_the_bot_are_refused(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", calendar.ready_to_post)
		self.site.login("studio-bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", calendar.ready_to_post)
		self.login("ali")
		self.assertIsNotNone(self.call(calendar.ready_to_post))


class TestActuals(Base):
	def setUp(self):
		super().setUp()
		self.post("SP-A", datetime(2026, 11, 23, 20, 0), status="Scheduled")
		self.actual("111", datetime(2026, 11, 23, 20, 5), permalink="https://www.instagram.com/reel/AAA/")

	def row(self, name):
		return self.site.row("Studio Actual", name)

	def test_matching_links_the_actual_and_the_planned_post_becomes_published_as_matched(self):
		out = self.call(calendar.actual_match, actual_id="instagram:111", post_id="SP-A")
		assert_matches_shape(out, "calendar.actual_match")
		self.assertEqual((out["post_id"], out["match"]), ("SP-A", "hand"))
		post = self.site.row("Social Post", "SP-A")
		self.assertEqual((post["status"], post["workflow_state"], post["posted_how"], post["posted_by"]), ("Published", "Published", "matched", "instagram"))
		self.assertEqual((post["published_at"], post["ig_permalink"]), (datetime(2026, 11, 23, 20, 5), "https://www.instagram.com/reel/AAA/"))
		self.assertEqual(self.site.row("Studio Piece", "PC-00188")["stage"], "Posted")
		self.assertEqual(self.call(calendar.drift)["counts"]["unplanned"], 0)

	def test_a_post_that_is_not_planned_is_linked_but_not_changed(self):
		self.site.row("Social Post", "SP-A")["status"] = "Cancelled"
		out = self.call(calendar.actual_match, actual_id="instagram:111", post_id="SP-A")
		self.assertEqual(out["post_id"], "SP-A")
		self.assertEqual(self.site.row("Social Post", "SP-A")["status"], "Cancelled")

	def test_matching_twice_is_already_done_and_another_post_is_refused(self):
		self.call(calendar.actual_match, actual_id="instagram:111", post_id="SP-A")
		self.assertEqual(self.refused("ALREADY_DONE", calendar.actual_match, actual_id="instagram:111", post_id="SP-A")["current"]["post_id"], "SP-A")
		self.post("SP-B", datetime(2026, 11, 23, 21, 0))
		e = self.refused("VALIDATION", calendar.actual_match, actual_id="instagram:111", post_id="SP-B")
		self.assertEqual(e["field"], "actual_id")

	def test_a_tiktok_post_does_not_fit_an_instagram_slot_and_the_other_way(self):
		self.actual("t1", datetime(2026, 11, 23, 20, 5), platform="tiktok")
		e = self.refused("VALIDATION", calendar.actual_match, actual_id="tiktok:t1", post_id="SP-A")
		self.assertEqual(e["field"], "post_id")
		self.post("SP-T", datetime(2026, 11, 23, 20, 0), channel="TikTok")
		e = self.refused("VALIDATION", calendar.actual_match, actual_id="instagram:111", post_id="SP-T")
		self.assertEqual(e["field"], "post_id")
		out = self.call(calendar.actual_match, actual_id="tiktok:t1", post_id="SP-T")
		self.assertEqual(out["platform"], "tiktok")

	def test_not_found_actual_or_post(self):
		self.refused("NOT_FOUND", calendar.actual_match, actual_id="instagram:nope", post_id="SP-A")
		self.refused("NOT_FOUND", calendar.actual_match, actual_id="instagram:111", post_id="SP-NOPE")
		self.refused("NOT_FOUND", calendar.actual_ignore, actual_id="instagram:nope")

	def test_ignoring_marks_it_not_ours_and_it_leaves_the_unplanned_list(self):
		out = self.call(calendar.actual_ignore, actual_id="instagram:111")
		assert_matches_shape(out, "calendar.actual_ignore")
		self.assertEqual((out["match"], out["post_id"]), ("ignored", None))
		self.assertEqual(self.call(calendar.drift)["unplanned"], [])

	def test_ignoring_twice_is_already_done_and_a_matched_one_cannot_be_ignored(self):
		self.call(calendar.actual_ignore, actual_id="instagram:111")
		self.refused("ALREADY_DONE", calendar.actual_ignore, actual_id="instagram:111")
		self.actual("222", datetime(2026, 11, 23, 20, 5), post="SP-A", match="hand")
		self.assertEqual(self.refused("VALIDATION", calendar.actual_ignore, actual_id="instagram:222")["field"], "actual_id")

	def test_an_ignored_actual_can_still_be_matched_by_a_person(self):
		self.call(calendar.actual_ignore, actual_id="instagram:111")
		out = self.call(calendar.actual_match, actual_id="instagram:111", post_id="SP-A")
		self.assertEqual(out["match"], "hand")

	def test_roles_and_shadow(self):
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", calendar.actual_match, actual_id="instagram:111", post_id="SP-A")
			self.refused("NOT_PERMITTED", calendar.actual_ignore, actual_id="instagram:111")
		self.login("abdelrahman", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.actual_match, actual_id="instagram:111", post_id="SP-A")
		self.refused("SHADOW_MODE", calendar.actual_ignore, actual_id="instagram:111")

	def test_replay(self):
		a = self.w.call(calendar.actual_match, actual_id="instagram:111", post_id="SP-A", request_id="am-1")
		b = self.w.call(calendar.actual_match, actual_id="instagram:111", post_id="SP-A", request_id="am-1")
		self.assertEqual(a, b)
		a = self.w.call(calendar.actual_ignore, actual_id="instagram:111", request_id="ai-1")
		self.assertIsNone(a)  # the matched one cannot be ignored: refused the first time, so refused again, not replayed
		self.assertEqual(self.site.error["error"]["code"], "VALIDATION")


class TestChecks(Base):
	def claim(self):
		self.site.add("Studio Claim", name="CL-1", claim_id="thawing", status="HOLD", text_en="thawing instructions", keywords_json='["thaw"]')

	def test_the_list_counts_blocks_and_warnings_with_the_row_shape(self):
		self.claim()
		self.site.row("Social Post", "SP-2026-00224")["caption"] = "Thaw it first #JarzEgypt"
		self.site.add("Social Post", name="SP-DUP", studio_piece="PC-00188", studio_version="PC-00188-v1", studio_channel="Feed reel", slot_time=datetime(2026, 11, 30, 20), status="Draft", posting_mode="By system", title="Again")  # fmt: skip
		out = self.call(calendar.checks)
		assert_matches_shape(out, "calendar.checks")
		self.assertEqual((out["block"], out["warn"]), (1, 1))
		first = out["items"][0]
		self.assertEqual((first["code"], first["severity"], first["post_id"], first["piece_id"], first["date"], first["time"], first["channel"]), ("R3", "block", "SP-2026-00224", "PC-00188", "2026-11-27", "20:00", "Feed reel"))
		self.assertEqual(out["items"][1]["code"], "R6")
		self.assertIn("thawing instructions", first["message"])

	def test_a_piece_in_review_with_no_slot_is_r9_with_no_date(self):
		self.assertEqual([r for r in self.call(calendar.checks)["items"] if r["code"] == "R9"], [])  # both pieces In review have a slot
		self.site.row("Studio Piece", "PC-00004")["stage"] = "In review"
		out = self.call(calendar.checks)
		(row,) = [r for r in out["items"] if r["code"] == "R9"]
		self.assertEqual((row["piece_id"], row["post_id"], row["date"], row["time"], row["severity"]), ("PC-00004", None, None, None, "block"))
		self.assertIn('The piece "Not mine" is at In review', row["message"])
		assert_matches_shape(out, "calendar.checks")

	def test_a_flavour_named_before_its_launch_is_r1_and_a_paused_one_r2(self):
		s = self.site
		s.row("Studio Flavour", "mango-cheesecake").update(status="coming", flavour_name="Mango Cheesecake", name_keywords="mango")
		s.add("Studio Moment", name="MOM-L", kind="launch", title="Mango launch", effective_date=date(2026, 11, 30), date=date(2026, 11, 30), flavour="mango-cheesecake", reveal_time="12:00:00", archived=0)  # fmt: skip
		s.row("Social Post", "SP-2026-00224")["title"] = "Mango is here"
		out = self.call(calendar.checks)
		rows = [r for r in out["items"] if r["code"] == "R1"]
		self.assertEqual(len(rows), 1)
		self.assertIn("launches Mon 30 Nov at 12:00", rows[0]["message"])
		s.row("Studio Flavour", "mango-cheesecake")["status"] = "paused"
		s.row("Studio Moment", "MOM-L")["launch_stage"] = "paused"
		out = self.call(calendar.checks)
		self.assertEqual([r["code"] for r in out["items"] if r["code"] in ("R1", "R2")], ["R2"])

	def test_a_reading_with_a_wrong_price_date_or_label_is_read_from_the_file(self):
		s = self.site
		s.add("Studio Moment", name="MOM-L", kind="launch", title="Mango launch", effective_date=date(2026, 11, 30), date=date(2026, 11, 30), flavour="mango-cheesecake", launch_stage="teasing", label="old", archived=0)  # fmt: skip
		s.row("Social Post", "SP-2026-00224").update(moment="MOM-L", moment_offset_days=-3)
		s.row("Studio Flavour", "mango-cheesecake").update(item_code="Mango")
		s.add("Item Price", name="IP-1", item_code="Mango Large", selling=1, price_list_rate=160, valid_from=date(2026, 1, 1), modified=datetime(2026, 1, 1))
		s.add("Jarz Bundle", name="JB-1", bundle_name="Jarz Signature Trio", bundle_price=480, disabled=0)
		s.add("Studio Creative Reading", name="PC-00188-v1::read", version="PC-00188-v1", text_en="Order now", prices_json="[999]", date_ref=date(2026, 12, 1), date_words_json='["tomorrow"]', label="new")  # fmt: skip
		out = self.call(calendar.checks)
		self.assertEqual(sorted(r["code"] for r in out["items"] if r["code"] != "R9"), ["R4", "R7", "R7", "R8"])

	def test_days_must_be_one_to_365_and_a_far_post_is_outside_the_default_window(self):
		for bad in (0, 366, "x"):
			self.assertEqual(self.refused("VALIDATION", calendar.checks, days=bad)["field"], "days")
		self.claim()
		self.site.row("Social Post", "SP-2026-00224").update(caption="thaw", slot_time=datetime(2027, 3, 1, 20))
		self.assertEqual([r for r in self.call(calendar.checks)["items"] if r["code"] == "R3"], [])
		self.assertEqual(len([r for r in self.call(calendar.checks, days=365)["items"] if r["code"] == "R3"]), 1)

	def test_roles(self):
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", calendar.checks)
		self.login("abdelrahman")
		self.assertIsNotNone(self.call(calendar.checks))

	def test_post_get_checks_is_the_union_of_the_r_checks_for_the_post_and_what_stops_it_going_out(self):
		self.claim()
		self.site.row("Social Post", "SP-2026-00224")["caption"] = "Thaw it first #JarzEgypt"
		post = self.call(calendar.post_get, post_id="SP-2026-00224")
		assert_matches_shape(post, "calendar.post_get")
		codes = [c["code"] for c in post["checks"]]
		self.assertIn("R3", codes)  # from the calendar checks
		self.assertTrue(any(c in codes for c in ("not_approved", "no_version", "changed_after_approval")))  # from publishable
		r3 = next(c for c in post["checks"] if c["code"] == "R3")
		self.assertEqual(r3["severity"], "block")
		other = self.call(calendar.post_get, post_id="SP-2026-00218")
		self.assertNotIn("R3", [c["code"] for c in other["checks"]])


if __name__ == "__main__":
	unittest.main()
