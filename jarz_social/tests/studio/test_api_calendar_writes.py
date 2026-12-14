"""calendar writes: post_set, post_move, post_wont_post, post_mark_posted, post_retry, frame_set (API_CONTRACT 3.7)."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import calendar
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

REQ = iter(f"req-{i:04d}" for i in range(1, 10000))


def rid():
	return next(REQ)


class Base(unittest.TestCase):
	def setUp(self):
		p = mock.patch.object(frappe, "flags", SimpleNamespace(), create=True)  # the lifecycle's service flag
		p.start()
		self.addCleanup(p.stop)
		self.w = World(self)
		self.site = self.w.site
		self.login("ali")

	def login(self, who, mode="Live"):
		self.site.login(USERS[who], ROLES[who], mode)

	def call(self, fn, **kw):
		if "request_id" not in kw:
			kw["request_id"] = rid()
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)
		return self.site.error["error"]

	def row(self, name):
		return self.site.row("Social Post", name)

	def approve_reel(self):
		"""PC-00188 approved with its post waiting: what a reel looks like once Abdelrahman said yes."""
		s = self.site
		s.row("Studio Version", "PC-00188-v1").update(review_outcome="Approved", reviewed_by="abdelrahman", locked=1)
		s.row("Studio Piece", "PC-00188")["stage"] = "Approved"

	def approve_static(self):
		s = self.site
		s.row("Studio Version", "PC-00163-v2").update(review_outcome="Approved", reviewed_by="abdelrahman", locked=1)
		s.row("Studio Piece", "PC-00163")["stage"] = "Approved"


class TestPostSet(Base):
	def test_a_slot_is_made_for_a_piece_with_its_current_version(self):
		out = self.call(calendar.post_set, piece_id="PC-00188", slot_time="2026-12-20T20:00:00+02:00")
		assert_matches_shape(out, "calendar.post_set")
		post = out["post"]
		self.assertEqual((post["channel"], post["slot_time"], post["status"]), ("Feed reel", "2026-12-20T20:00:00+02:00", "Draft"))
		self.assertEqual((post["version_id"], post["posting_mode"], post["piece"]["id"]), ("PC-00188-v1", "By system", "PC-00188"))
		self.assertEqual(out["warnings"], [])
		self.assertEqual(self.row(post["id"])["studio_version"], "PC-00188-v1")

	def test_a_static_goes_out_by_hand_by_default_and_an_explicit_mode_wins(self):
		out = self.call(calendar.post_set, piece_id="PC-00163", slot_time="2026-12-05T13:00:00+02:00")
		self.assertEqual((out["post"]["channel"], out["post"]["posting_mode"]), ("Feed static", "By hand"))
		out = self.call(calendar.post_set, piece_id="PC-00163", slot_time="2026-12-09T13:00:00+02:00", posting_mode="By system")
		self.assertEqual(out["post"]["posting_mode"], "By system")

	def test_the_caption_the_note_and_the_owner_are_kept(self):
		out = self.call(
			calendar.post_set, piece_id="PC-00163", slot_time="2026-12-05T13:00:00+02:00",
			caption="اتعاملي مع نفسك بلطف\n#JarzEgypt", post_how="Save the files", note="for the weekend", assignee="abdelrahman",
		)  # fmt: skip
		post = out["post"]
		self.assertEqual((post["post_how"], post["note"], post["assignee"]["key"], post["caption_ready"]), ("Save the files", "for the weekend", "abdelrahman", True))
		self.assertTrue(post["caption"].endswith("#JarzEgypt"))

	def test_an_edit_changes_what_was_sent_and_leaves_the_rest(self):
		out = self.call(calendar.post_set, post_id="SP-2026-00224", caption="مانجا ولا فستق؟ #JarzEgypt جديد")
		assert_matches_shape(out, "calendar.post_set")
		self.assertEqual(out["post"]["id"], "SP-2026-00224")
		self.assertIn("جديد", self.row("SP-2026-00224")["caption"])
		self.assertEqual(self.row("SP-2026-00224")["slot_time"], datetime(2026, 11, 27, 20))
		self.call(calendar.post_set, post_id="SP-2026-00224", caption=None)  # null clears
		self.assertIsNone(self.row("SP-2026-00224")["caption"])
		self.assertEqual(self.row("SP-2026-00224")["caption_ready"], 0)

	def test_a_missing_channel_slot_or_unknown_ids_are_refused_in_plain_words(self):
		e = self.refused("VALIDATION", calendar.post_set, slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual(e["field"], "channel")
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188")
		self.assertEqual(e["field"], "slot_time")
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-NOPE", channel="Feed reel", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual(e["field"], "piece_id")
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188", channel="Newsletter", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual(e["field"], "channel")
		self.refused("NOT_FOUND", calendar.post_set, post_id="SP-NOPE", caption="x")
		self.refused("NOT_FOUND", calendar.post_set, post_id="SP-NOPE", caption="x")

	def test_the_version_must_belong_to_the_piece_and_be_the_current_one(self):
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188", version_id="PC-00163-v2", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual((e["field"], e["message"]), ("version_id", "The version belongs to another piece."))
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00163", version_id="PC-00163-v1", slot_time="2026-12-05T13:00:00+02:00")
		self.assertEqual(e["field"], "version_id")
		self.assertIn("not the current version", e["message"])
		out = self.call(calendar.post_set, version_id="PC-00163-v2", channel="Feed static", slot_time="2026-12-05T13:00:00+02:00")
		self.assertEqual(out["post"]["piece"]["id"], "PC-00163")  # the piece follows the version

	def test_a_post_already_on_an_old_version_can_still_have_its_caption_edited(self):
		self.row("SP-2026-00218")["studio_version"] = "PC-00163-v1"
		out = self.call(calendar.post_set, post_id="SP-2026-00218", caption="new words #JarzEgypt")
		self.assertEqual(out["post"]["version_id"], "PC-00163-v1")

	def test_the_channel_must_fit_the_piece(self):
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188", channel="Feed static", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual(e["field"], "channel")
		self.assertIn("does not fit", e["message"])

	def test_an_old_post_whose_channel_no_longer_fits_its_piece_still_moves_and_takes_a_caption(self):
		post = self.row("SP-2026-00218")
		piece = self.site.row("Studio Piece", post["studio_piece"])
		piece["use"] = "Trial + paid"  # the piece's use changed after the post was planned as a feed reel
		post["studio_channel"] = "Feed reel"
		out = self.call(calendar.post_set, post_id="SP-2026-00218", caption="new words #JarzEgypt")
		self.assertEqual(out["post"]["id"], "SP-2026-00218")
		e = self.refused("VALIDATION", calendar.post_set, post_id="SP-2026-00218", channel="TikTok")
		self.assertEqual(e["field"], "channel")  # changing the channel is checked

	def test_a_post_owned_by_claude_is_never_by_hand(self):
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00163", slot_time="2026-12-05T13:00:00+02:00", assignee_team="claude")
		self.assertEqual(e["field"], "posting_mode")
		self.assertEqual(e["message"], "This post is posted by hand, and Claude does not post by hand. Choose the person who posts it.")
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00163", slot_time="2026-12-05T13:00:00+02:00", posting_mode="Sometimes")
		self.assertEqual(e["field"], "posting_mode")

	def test_an_imported_static_with_no_poster_moves_and_takes_a_caption(self):
		self.row("SP-2026-00218").update(posting_mode="By hand", assignee=None, assignee_team=None)  # the importer's state
		out = self.call(calendar.post_set, post_id="SP-2026-00218", slot_time="2026-12-06T13:00:00+02:00")
		self.assertEqual(out["post"]["posting_mode"], "By hand")
		out = self.call(calendar.post_set, post_id="SP-2026-00218", caption="new words #JarzEgypt")
		self.assertEqual(self.row("SP-2026-00218")["caption"], "new words #JarzEgypt")

	def test_a_stored_hand_post_still_naming_claude_is_not_a_dead_end_for_other_edits(self):
		self.row("SP-2026-00218").update(posting_mode="By hand", assignee=None, assignee_team="claude")  # a row imported before the fix
		self.call(calendar.post_set, post_id="SP-2026-00218", slot_time="2026-12-06T13:00:00+02:00")
		self.call(calendar.post_set, post_id="SP-2026-00218", caption="new words #JarzEgypt")
		self.row("SP-2026-00218")["posting_mode"] = "By system"
		e = self.refused("VALIDATION", calendar.post_set, post_id="SP-2026-00218", posting_mode="By hand")
		self.assertEqual(e["field"], "posting_mode")  # changing the way it goes out is checked: choose a poster
		self.row("SP-2026-00218")["posting_mode"] = "By hand"
		self.call(calendar.post_set, post_id="SP-2026-00218", assignee_team="creators")  # choosing one repairs it
		self.assertEqual(self.row("SP-2026-00218")["assignee_team"], "creators")

	def test_a_parked_piece_gets_no_slot(self):
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00002", channel="Feed static", slot_time="2026-12-05T13:00:00+02:00")
		self.assertEqual(e["field"], "piece_id")

	# ---- the flavour rule --------------------------------------------------------------------------
	def coming_flavour(self):
		s = self.site
		s.row("Studio Flavour", "mango-cheesecake").update(status="coming", available_from=date(2026, 12, 10))
		s.add("Studio Piece Flavour", parent="PC-00188", parenttype="Studio Piece", flavour="mango-cheesecake", idx=1)

	def test_a_flavour_that_is_not_on_sale_that_day_refuses_the_slot(self):
		self.coming_flavour()
		e = self.refused("GATE_FAILED", calendar.post_set, piece_id="PC-00188", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual([p["code"] for p in e["problems"]], ["flavour_not_live"])
		self.assertIn("Mango Cheesecake is out from 2026-12-10", e["problems"][0]["message"])
		out = self.call(calendar.post_set, piece_id="PC-00188", slot_time="2026-12-10T20:00:00+02:00")
		assert_matches_shape(out, "calendar.post_set")

	def test_a_post_pinned_to_that_flavours_launch_is_allowed(self):
		self.coming_flavour()
		self.site.add("Studio Moment", name="MOM-LAUNCH", kind="launch", title="Mango launch", effective_date=date(2026, 12, 1), date=date(2026, 12, 1), flavour="mango-cheesecake", archived=0)
		out = self.call(calendar.post_set, piece_id="PC-00188", moment_id="MOM-LAUNCH", slot_time="2026-12-01T20:00:00+02:00")
		self.assertEqual(out["post"]["moment"]["id"], "MOM-LAUNCH")

	# ---- the moment ----------------------------------------------------------------------------------
	def moment(self):
		self.site.add("Studio Moment", name="MOM-X", kind="hero_window", title="December push", effective_date=date(2026, 12, 4), date=date(2026, 12, 4), archived=0)

	def test_a_pinned_slot_takes_its_date_from_the_moment_and_keeps_the_clock(self):
		self.moment()
		out = self.call(calendar.post_set, piece_id="PC-00188", moment_id="MOM-X", moment_offset_days=2, slot_time="2026-12-01T20:30:00+02:00")
		post = out["post"]
		self.assertEqual(post["slot_time"], "2026-12-06T20:30:00+02:00")
		self.assertEqual((post["moment"]["id"], post["moment_offset_days"]), ("MOM-X", 2))

	def test_typing_another_day_drops_the_pin_but_a_new_clock_time_keeps_it(self):
		self.moment()
		out = self.call(calendar.post_set, piece_id="PC-00188", moment_id="MOM-X", slot_time="2026-12-04T20:00:00+02:00")
		pid = out["post"]["id"]
		out = self.call(calendar.post_set, post_id=pid, slot_time="2026-12-04T18:00:00+02:00")
		self.assertEqual((out["post"]["slot_time"], out["post"]["moment"]["id"]), ("2026-12-04T18:00:00+02:00", "MOM-X"))
		out = self.call(calendar.post_set, post_id=pid, slot_time="2026-12-07T18:00:00+02:00")
		self.assertIsNone(out["post"]["moment"])
		self.assertIsNone(out["post"]["moment_offset_days"])

	def test_a_moment_with_no_date_or_an_unknown_one_is_refused(self):
		self.site.add("Studio Moment", name="MOM-EMPTY", kind="launch", archived=0)
		e = self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188", moment_id="MOM-EMPTY", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual(e["field"], "moment_id")
		self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188", moment_id="MOM-NOPE", slot_time="2026-12-02T20:00:00+02:00")

	# ---- the consistency checks guard the write -----------------------------------------------------
	def fill_day(self, n, day=date(2026, 12, 2)):
		for i in range(n):
			self.site.add("Social Post", name=f"SP-DAY-{i}", studio_piece=None, studio_channel="Feed static", slot_time=datetime(day.year, day.month, day.day, 9 + i), status="Draft", posting_mode="By hand", title=f"Day {i}")

	def test_a_write_that_adds_a_blocking_check_is_refused_with_the_messages_and_changes_nothing(self):
		self.fill_day(3)
		before = len(self.site.rows("Social Post"))
		e = self.refused("GATE_FAILED", calendar.post_set, piece_id="PC-00188", channel="Feed reel", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual([p["code"] for p in e["problems"]], ["R5"])
		self.assertIn("4 feed posts are planned on Wed 2 Dec", e["problems"][0]["message"])
		self.assertEqual(len(self.site.rows("Social Post")), before)

	def test_a_write_that_adds_a_warning_goes_through_and_returns_it(self):
		self.fill_day(2)
		out = self.call(calendar.post_set, piece_id="PC-00188", channel="Feed reel", slot_time="2026-12-02T20:00:00+02:00")
		assert_matches_shape(out, "calendar.post_set")
		self.assertEqual(sorted((w["code"], w["severity"]) for w in out["warnings"]), [("R5", "warn"), ("R6", "warn")])  # R6: the piece already has a post on 27 Nov

	def test_a_problem_that_was_already_there_does_not_stop_an_unrelated_edit(self):
		self.fill_day(4)
		out = self.call(calendar.post_set, post_id="SP-2026-00224", caption="مانجا ولا فستق؟ #JarzEgypt")
		self.assertEqual(out["warnings"], [])

	def test_a_banned_claim_in_the_caption_is_refused(self):
		self.site.add("Studio Claim", name="CL-1", claim_id="thawing", status="HOLD", text_en="thawing instructions", keywords_json='["thaw"]')
		e = self.refused("GATE_FAILED", calendar.post_set, post_id="SP-2026-00224", caption="Thaw it first #JarzEgypt")
		self.assertEqual([p["code"] for p in e["problems"]], ["R3"])

	def test_giving_the_last_missing_slot_clears_r9_and_the_piece_stays_approved_until_its_post_check_passes(self):
		self.approve_reel()
		self.site.row("Social Post", "SP-2026-00224")["status"] = "Cancelled"
		out = self.call(calendar.post_set, piece_id="PC-00188", slot_time="2026-12-02T20:00:00+02:00")
		# a new dated system post is a Draft until its pre-post check passes: the piece reads Approved, not Scheduled
		self.assertEqual(out["post"]["piece"]["stage"], "Approved")
		self.assertEqual(self.site.row("Studio Piece", "PC-00188")["stage"], "Approved")

	# ---- the state machine -------------------------------------------------------------------------
	def test_a_post_that_went_out_cannot_be_edited(self):
		self.row("SP-2026-00224")["status"] = "Published"
		e = self.refused("GATE_FAILED", calendar.post_set, post_id="SP-2026-00224", caption="x #JarzEgypt")
		self.assertEqual(e["problems"][0]["code"], "published")
		self.assertEqual(e["message"], "This post has already gone out, so it cannot be changed.")

	def test_a_post_being_sent_cannot_be_edited(self):
		self.row("SP-2026-00224")["status"] = "Publishing"
		e = self.refused("GATE_FAILED", calendar.post_set, post_id="SP-2026-00224", caption="x")
		self.assertEqual(e["problems"][0]["code"], "publishing")

	def test_only_the_founder_brings_a_cancelled_post_back(self):
		self.row("SP-2026-00224").update(status="Cancelled", skip_reason="Not this week")
		e = self.refused("GATE_FAILED", calendar.post_set, post_id="SP-2026-00224", caption="x")
		self.assertEqual(e["problems"][0]["code"], "cancelled")
		self.login("abdelrahman")
		out = self.call(calendar.post_set, post_id="SP-2026-00224", caption="back #JarzEgypt")
		self.assertEqual(out["post"]["status"], "Draft")
		self.assertIsNone(out["post"]["skip_reason"])

	def test_stale_copy_returns_the_fresh_post(self):
		e = self.refused("STALE", calendar.post_set, post_id="SP-2026-00224", caption="x", base_modified="2026-11-20T09:00:00+02:00")
		self.assertEqual(e["current"]["id"], "SP-2026-00224")
		out = self.call(calendar.post_set, post_id="SP-2026-00224", caption="x #JarzEgypt", base_modified="2026-11-25T09:00:00+02:00")
		self.assertEqual(out["post"]["id"], "SP-2026-00224")

	# ---- roles, shadow, replay -----------------------------------------------------------------------
	def test_the_roles(self):
		self.login("kareem")
		self.refused("NOT_PERMITTED", calendar.post_set, post_id="SP-2026-00224", caption="x")
		self.login("reem")  # the story lead: story posts only
		e = self.refused("NOT_PERMITTED", calendar.post_set, post_id="SP-2026-00224", caption="x")
		self.assertIn("story post", e["message"])
		self.refused("NOT_PERMITTED", calendar.post_set, piece_id="PC-00188", slot_time="2026-12-02T20:00:00+02:00")
		out = self.call(calendar.post_set, piece_id="PC-00003", slot_time="2026-12-03T10:00:00+02:00")
		self.assertEqual((out["post"]["channel"], out["post"]["posting_mode"]), ("Story", "By hand"))
		self.login("abdelrahman")
		self.assertIsNotNone(self.call(calendar.post_set, post_id="SP-2026-00224", caption="x #JarzEgypt"))

	def test_shadow_mode_refuses(self):
		self.login("ali", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.post_set, post_id="SP-2026-00224", caption="x")

	def test_a_retry_with_the_same_request_id_changes_nothing_twice(self):
		n = len(self.site.rows("Social Post"))
		first = self.call(calendar.post_set, piece_id="PC-00188", slot_time="2026-12-02T20:00:00+02:00", request_id="same-1")
		again = self.call(calendar.post_set, piece_id="PC-00188", slot_time="2026-12-02T20:00:00+02:00", request_id="same-1")
		self.assertEqual(first, again)
		self.assertEqual(len(self.site.rows("Social Post")), n + 1)
		self.refused("VALIDATION", calendar.post_set, piece_id="PC-00188", slot_time="2026-12-03T20:00:00+02:00", request_id="same-1")
		self.assertEqual(self.site.error["error"]["field"], "request_id")


class TestPostMove(Base):
	def test_a_post_moves_to_a_new_slot(self):
		out = self.call(calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00")
		assert_matches_shape(out, "calendar.post_move")
		self.assertEqual(out["post"]["slot_time"], "2026-11-28T19:00:00+02:00")
		self.assertEqual(self.row("SP-2026-00224")["slot_time"], datetime(2026, 11, 28, 19))

	def test_moving_a_pinned_post_to_another_day_clears_its_moment(self):
		self.site.add("Studio Moment", name="MOM-X", kind="hero_window", title="Push", effective_date=date(2026, 11, 27), date=date(2026, 11, 27), archived=0)
		self.row("SP-2026-00224").update(moment="MOM-X", moment_offset_days=0)
		out = self.call(calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-29T20:00:00+02:00")
		self.assertIsNone(out["post"]["moment"])
		self.assertIsNone(self.row("SP-2026-00224")["moment_offset_days"])

	def test_a_published_post_cannot_move(self):
		self.row("SP-2026-00224")["status"] = "Published"
		e = self.refused("ALREADY_DONE", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00")
		self.assertEqual(e["current"]["id"], "SP-2026-00224")

	def test_a_cancelled_or_sending_post_cannot_move(self):
		self.row("SP-2026-00224")["status"] = "Cancelled"
		self.assertEqual(self.refused("GATE_FAILED", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00")["problems"][0]["code"], "cancelled")
		self.row("SP-2026-00224")["status"] = "Publishing"
		self.assertEqual(self.refused("GATE_FAILED", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00")["problems"][0]["code"], "publishing")

	def test_a_move_that_adds_a_blocking_check_is_refused(self):
		for i in range(3):
			self.site.add("Social Post", name=f"SP-DAY-{i}", studio_channel="Feed static", slot_time=datetime(2026, 12, 2, 9 + i), status="Draft", title=f"Day {i}")
		e = self.refused("GATE_FAILED", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual([p["code"] for p in e["problems"]], ["R5"])
		self.assertEqual(self.row("SP-2026-00224")["slot_time"], datetime(2026, 11, 27, 20))

	def test_a_move_into_a_day_the_flavour_is_not_out_is_refused(self):
		self.site.row("Studio Flavour", "mango-cheesecake").update(status="coming", available_from=date(2026, 12, 10))
		self.site.add("Studio Piece Flavour", parent="PC-00188", parenttype="Studio Piece", flavour="mango-cheesecake", idx=1)
		e = self.refused("GATE_FAILED", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-12-02T20:00:00+02:00")
		self.assertEqual(e["problems"][0]["code"], "flavour_not_live")

	def test_the_time_is_needed_and_the_post_must_exist_and_be_fresh(self):
		self.assertEqual(self.refused("VALIDATION", calendar.post_move, post_id="SP-2026-00224")["field"], "slot_time")
		self.refused("NOT_FOUND", calendar.post_move, post_id="SP-NOPE", slot_time="2026-11-28T19:00:00+02:00")
		self.refused("STALE", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00", base_modified="2026-11-01T00:00:00+02:00")

	def test_moving_to_the_same_time_changes_nothing(self):
		out = self.call(calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-27T20:00:00+02:00")
		self.assertEqual(out["post"]["slot_time"], "2026-11-27T20:00:00+02:00")

	def test_roles_and_shadow(self):
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00")
		self.login("ali", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00")

	def test_replay(self):
		a = self.call(calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00", request_id="mv-1")
		b = self.call(calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T19:00:00+02:00", request_id="mv-1")
		self.assertEqual(a, b)


class TestWontPost(Base):
	def test_a_post_is_cancelled_with_its_reason_and_the_piece_loses_its_slot(self):
		self.approve_reel()
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Scheduled"
		out = self.call(calendar.post_wont_post, post_id="SP-2026-00224", reason="Not this week")
		assert_matches_shape(out, "calendar.post_wont_post")
		self.assertEqual((out["status"], out["skip_reason"]), ("Cancelled", "Not this week"))
		self.assertEqual(self.row("SP-2026-00224")["workflow_state"], "Cancelled")
		self.assertEqual(self.site.row("Studio Piece", "PC-00188")["stage"], "Approved")

	def test_the_reason_is_needed(self):
		for reason in (None, "", "   "):
			e = self.refused("VALIDATION", calendar.post_wont_post, post_id="SP-2026-00224", reason=reason)
			self.assertEqual(e["field"], "reason")

	def test_a_post_that_went_out_or_is_already_cancelled_is_already_done(self):
		self.row("SP-2026-00224")["status"] = "Published"
		self.assertEqual(self.refused("ALREADY_DONE", calendar.post_wont_post, post_id="SP-2026-00224", reason="x")["current"]["status"], "Published")
		self.row("SP-2026-00224")["status"] = "Cancelled"
		self.refused("ALREADY_DONE", calendar.post_wont_post, post_id="SP-2026-00224", reason="x")

	def test_a_post_being_sent_cannot_be_cancelled(self):
		self.row("SP-2026-00224")["status"] = "Publishing"
		self.assertEqual(self.refused("VALIDATION", calendar.post_wont_post, post_id="SP-2026-00224", reason="x")["field"], "post_id")

	def test_not_found_roles_and_shadow(self):
		self.refused("NOT_FOUND", calendar.post_wont_post, post_id="SP-NOPE", reason="x")
		self.login("kareem")
		self.refused("NOT_PERMITTED", calendar.post_wont_post, post_id="SP-2026-00224", reason="x")
		self.login("reem")
		self.refused("NOT_PERMITTED", calendar.post_wont_post, post_id="SP-2026-00224", reason="x")  # not a story
		self.login("abdelrahman", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.post_wont_post, post_id="SP-2026-00224", reason="x")

	def test_the_story_lead_cancels_a_story_post(self):
		self.site.add("Social Post", name="SP-STORY", studio_piece="PC-00003", studio_channel="Story", slot_time=datetime(2026, 11, 26, 10), status="Draft", posting_mode="By hand", title="Story set")
		self.login("reem")
		out = self.call(calendar.post_wont_post, post_id="SP-STORY", reason="No photos")
		self.assertEqual(out["status"], "Cancelled")

	def test_replay(self):
		a = self.call(calendar.post_wont_post, post_id="SP-2026-00224", reason="x", request_id="w-1")
		b = self.call(calendar.post_wont_post, post_id="SP-2026-00224", reason="x", request_id="w-1")
		self.assertEqual(a, b)


class TestMarkPosted(Base):
	def test_an_approved_static_is_marked_posted_with_the_link(self):
		self.approve_static()
		self.row("SP-2026-00218")["status"] = "Scheduled"
		out = self.call(calendar.post_mark_posted, post_id="SP-2026-00218", link="https://www.instagram.com/p/EXAMPLE/")
		assert_matches_shape(out, "calendar.post_mark_posted")
		self.assertEqual((out["status"], out["posted_how"], out["permalink"]), ("Published", "hand", "https://www.instagram.com/p/EXAMPLE/"))
		self.assertEqual(out["posted_by"], "ali")
		self.assertIsNotNone(out["posted_at"])
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["stage"], "Posted")

	def test_a_facebook_link_is_kept_as_one_and_a_link_is_optional(self):
		self.approve_static()
		self.call(calendar.post_mark_posted, post_id="SP-2026-00218", link="https://www.facebook.com/jarz/posts/1")
		self.assertEqual(self.row("SP-2026-00218")["fb_permalink"], "https://www.facebook.com/jarz/posts/1")
		self.assertIsNone(self.row("SP-2026-00218").get("ig_permalink"))

	def test_a_draft_that_was_never_advanced_can_still_be_marked_posted(self):
		self.approve_static()
		self.assertEqual(self.row("SP-2026-00218")["status"], "Draft")
		out = self.call(calendar.post_mark_posted, post_id="SP-2026-00218")
		self.assertEqual((out["status"], out["permalink"]), ("Published", None))

	def test_a_version_that_is_not_approved_is_refused(self):
		e = self.refused("GATE_FAILED", calendar.post_mark_posted, post_id="SP-2026-00218")
		self.assertEqual(e["problems"][0]["message"], "This piece is not approved yet, so it cannot be posted.")
		self.assertEqual(self.row("SP-2026-00218")["status"], "Draft")

	def test_a_post_the_system_sends_cannot_be_marked_by_hand(self):
		self.approve_reel()
		e = self.refused("NOT_PERMITTED", calendar.post_mark_posted, post_id="SP-2026-00224")
		self.assertIn("system posts this one by itself", e["message"])

	def test_it_cannot_be_marked_twice_or_after_it_was_cancelled(self):
		self.approve_static()
		self.call(calendar.post_mark_posted, post_id="SP-2026-00218")
		self.assertEqual(self.refused("ALREADY_DONE", calendar.post_mark_posted, post_id="SP-2026-00218")["current"]["status"], "Published")
		self.row("SP-2026-00218")["status"] = "Cancelled"
		self.assertEqual(self.refused("GATE_FAILED", calendar.post_mark_posted, post_id="SP-2026-00218")["problems"][0]["code"], "cancelled")
		self.row("SP-2026-00218")["status"] = "Publishing"
		self.assertEqual(self.refused("GATE_FAILED", calendar.post_mark_posted, post_id="SP-2026-00218")["problems"][0]["code"], "publishing")

	def test_a_bad_link_is_refused(self):
		self.approve_static()
		self.assertEqual(self.refused("VALIDATION", calendar.post_mark_posted, post_id="SP-2026-00218", link="instagram.com/p/x")["field"], "link")

	def test_roles_not_found_and_shadow(self):
		self.approve_static()
		self.refused("NOT_FOUND", calendar.post_mark_posted, post_id="SP-NOPE")
		self.login("kareem")
		self.refused("NOT_PERMITTED", calendar.post_mark_posted, post_id="SP-2026-00218")
		self.login("reem")
		self.refused("NOT_PERMITTED", calendar.post_mark_posted, post_id="SP-2026-00218")  # a static is not hers
		self.login("abdelrahman")
		self.assertIsNotNone(self.call(calendar.post_mark_posted, post_id="SP-2026-00218"))

	def test_shadow(self):
		self.login("abdelrahman", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.post_mark_posted, post_id="SP-2026-00218")

	def test_replay(self):
		self.approve_static()
		a = self.call(calendar.post_mark_posted, post_id="SP-2026-00218", request_id="mp-1")
		b = self.call(calendar.post_mark_posted, post_id="SP-2026-00218", request_id="mp-1")
		self.assertEqual(a, b)


class TestRetry(Base):
	def setUp(self):
		super().setUp()

		def publishable(post, facts):  # the machine gate needs readings and attestations the stub world has not got
			outcome = self.site.row("Studio Version", post["studio_version"]).get("review_outcome")
			return [] if outcome == "Approved" else [{"code": "not_approved", "message": "This version is not approved."}]

		p = mock.patch("jarz_social.services.studio.approval.publishable", publishable)
		p.start()
		self.addCleanup(p.stop)

	def failed(self):
		self.approve_reel()
		self.row("SP-2026-00224").update(status="Failed", workflow_state="Failed", last_error="Instagram refused", attempts=5, approval_hash="h1", content_hash="h1", approved_by="abdelrahman")

	def test_a_failed_post_goes_back_to_scheduled_with_its_attempts_reset(self):
		self.failed()
		out = self.call(calendar.post_retry, post_id="SP-2026-00224")
		assert_matches_shape(out, "calendar.post_retry")
		self.assertEqual(out["status"], "Scheduled")
		row = self.row("SP-2026-00224")
		self.assertEqual((row["workflow_state"], row["attempts"], row["next_attempt_at"]), ("Scheduled", 0, None))

	def test_a_post_whose_approval_is_gone_is_refused(self):
		self.failed()
		self.site.row("Studio Version", "PC-00188-v1")["review_outcome"] = None
		e = self.refused("GATE_FAILED", calendar.post_retry, post_id="SP-2026-00224")
		self.assertIn("not_approved", [p["code"] for p in e["problems"]])
		self.assertEqual(self.row("SP-2026-00224")["status"], "Failed")

	def test_only_a_failed_post_is_retried(self):
		self.failed()
		self.row("SP-2026-00224")["status"] = "Scheduled"
		self.assertEqual(self.refused("ALREADY_DONE", calendar.post_retry, post_id="SP-2026-00224")["current"]["id"], "SP-2026-00224")
		self.row("SP-2026-00224")["status"] = "Published"
		self.refused("ALREADY_DONE", calendar.post_retry, post_id="SP-2026-00224")
		self.row("SP-2026-00224")["status"] = "Draft"
		self.assertEqual(self.refused("VALIDATION", calendar.post_retry, post_id="SP-2026-00224")["field"], "post_id")

	def test_not_found_roles_and_shadow(self):
		self.refused("NOT_FOUND", calendar.post_retry, post_id="SP-NOPE")
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", calendar.post_retry, post_id="SP-2026-00224")
		self.login("ali", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.post_retry, post_id="SP-2026-00224")

	def test_replay(self):
		self.failed()
		a = self.call(calendar.post_retry, post_id="SP-2026-00224", request_id="rt-1")
		b = self.call(calendar.post_retry, post_id="SP-2026-00224", request_id="rt-1")
		self.assertEqual(a, b)


class TestFrameSet(Base):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Version", name="PC-00003-v1", piece="PC-00003", version_no=1, kind="story", is_current=1, rating_open=1, hidden=0, locked=0)
		s.add("Studio Asset", name="AST-9", title="Story frame B", kind="Story frame", media="MED-000000121", rating_open=1, hidden=0, archived=0, status="New")
		s.add("Studio Version Frame", name="FR-1", parent="PC-00003-v1", parenttype="Studio Version", asset="AST-2", idx=1)
		s.add("Studio Version Frame", name="FR-2", parent="PC-00003-v1", parenttype="Studio Version", asset="AST-9", idx=2)
		s.row("Studio Piece", "PC-00003")["current_version"] = "PC-00003-v1"
		s.add("Social Post", name="SP-STORY", studio_piece="PC-00003", studio_version="PC-00003-v1", studio_channel="Story", slot_time=datetime(2026, 11, 25, 10), status="Scheduled", posting_mode="By hand", title="Story set")
		self.login("reem")

	def frame(self, n):
		return self.site.row("Studio Version Frame", f"FR-{n}")

	def test_a_frame_is_ticked_posted_and_the_story_stays_open_until_all_are_decided(self):
		out = self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="posted")
		assert_matches_shape(out, "calendar.frame_set")
		self.assertEqual(out["status"], "Scheduled")
		self.assertEqual([(f["position"], f["status"]) for f in out["frames"]], [(1, "posted"), (2, None)])
		self.assertEqual(out["frames"][0]["set_by"]["key"], "reem")
		self.assertEqual(self.frame(1)["status"], "posted")

	def test_the_story_is_published_when_every_frame_is_decided_and_one_went_out(self):
		self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="posted")
		out = self.call(calendar.frame_set, post_id="SP-STORY", position=2, status="skipped", reason="Blurry")
		self.assertEqual((out["status"], out["posted_how"], out["posted_by"]), ("Published", "hand", "reem"))
		self.assertEqual(self.site.row("Studio Piece", "PC-00003")["stage"], "Posted")

	def test_a_story_with_every_frame_skipped_is_cancelled_with_the_reasons(self):
		self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="skipped", reason="Blurry")
		out = self.call(calendar.frame_set, post_id="SP-STORY", position=2, status="skipped", reason="No time")
		self.assertEqual((out["status"], out["skip_reason"]), ("Cancelled", "Blurry; No time"))

	def test_a_skipped_frame_needs_a_reason_and_the_position_must_exist(self):
		self.assertEqual(self.refused("VALIDATION", calendar.frame_set, post_id="SP-STORY", position=1, status="skipped")["field"], "reason")
		self.assertEqual(self.refused("VALIDATION", calendar.frame_set, post_id="SP-STORY", position=3, status="posted")["field"], "position")
		self.assertEqual(self.refused("VALIDATION", calendar.frame_set, post_id="SP-STORY", position=0, status="posted")["field"], "position")
		self.assertEqual(self.refused("VALIDATION", calendar.frame_set, post_id="SP-STORY", position=1, status="open")["field"], "status")

	def test_the_same_answer_twice_and_a_closed_story_are_already_done(self):
		self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="posted")
		self.refused("ALREADY_DONE", calendar.frame_set, post_id="SP-STORY", position=1, status="posted")
		self.call(calendar.frame_set, post_id="SP-STORY", position=2, status="posted")
		e = self.refused("ALREADY_DONE", calendar.frame_set, post_id="SP-STORY", position=2, status="skipped", reason="x")
		self.assertEqual(e["current"]["status"], "Published")

	def test_only_a_story_by_hand_has_frames(self):
		self.login("ali")
		self.assertEqual(self.refused("VALIDATION", calendar.frame_set, post_id="SP-2026-00224", position=1, status="posted")["field"], "post_id")
		self.row("SP-STORY")["posting_mode"] = "By system"
		self.refused("NOT_PERMITTED", calendar.frame_set, post_id="SP-STORY", position=1, status="posted")

	def test_mark_posted_waits_for_the_frames(self):
		e = self.refused("GATE_FAILED", calendar.post_mark_posted, post_id="SP-STORY")
		self.assertEqual(e["problems"][0]["code"], "frames_open")
		self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="posted")
		self.call(calendar.frame_set, post_id="SP-STORY", position=2, status="skipped", reason="x")
		self.refused("ALREADY_DONE", calendar.post_mark_posted, post_id="SP-STORY")

	def test_a_story_with_no_frames_open_can_be_marked_posted_by_the_story_lead_without_review(self):
		self.site.rows("Studio Version Frame").clear()
		out = self.call(calendar.post_mark_posted, post_id="SP-STORY")
		self.assertEqual(out["status"], "Published")

	def test_roles_not_found_and_shadow(self):
		self.refused("NOT_FOUND", calendar.frame_set, post_id="SP-NOPE", position=1, status="posted")
		self.login("kareem")
		self.refused("NOT_PERMITTED", calendar.frame_set, post_id="SP-STORY", position=1, status="posted")
		self.login("reem", mode="Shadow")
		self.refused("SHADOW_MODE", calendar.frame_set, post_id="SP-STORY", position=1, status="posted")

	def test_replay(self):
		a = self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="posted", request_id="fr-1")
		b = self.call(calendar.frame_set, post_id="SP-STORY", position=1, status="posted", request_id="fr-1")
		self.assertEqual(a, b)

	def test_post_actions_match_calendar_write_endpoints(self):
		self.approve_reel()
		self.site.row("Studio Version", "PC-00003-v1")["review_outcome"] = "Approved"
		self.site.row("Studio Piece", "PC-00003")["stage"] = "Approved"
		for who in ("abdelrahman", "ali", "reem", "kareem"):
			for channel in ("Story", "Feed reel"):
				pid = "SP-STORY" if channel == "Story" else "SP-2026-00224"
				for mode in ("By hand", "By system"):
					for status in ("Draft", "Scheduled", "Failed", "Published", "Cancelled"):
						with self.subTest(who=who, channel=channel, mode=mode, status=status):
							self.login(who)
							self.row(pid).update(studio_channel=channel, posting_mode=mode, status=status, workflow_state=status)
							for fn in (1, 2):
								self.frame(fn).update(status="", reason=None)
							actions = set(self.call(calendar.post_get, post_id=pid)["actions"])

							# frame_set
							res = self.call(calendar.frame_set, post_id=pid, position=1, status="posted")
							if "frame_set" in actions:
								self.assertIsNotNone(res)
							else:
								self.assertIsNone(res)
								self.assertIn(self.site.error["error"]["code"], ("NOT_PERMITTED", "VALIDATION", "ALREADY_DONE"))

							# wont_post
							self.row(pid).update(status=status, workflow_state=status)
							res = self.call(calendar.post_wont_post, post_id=pid, reason="matrix check")
							if "wont_post" in actions:
								self.assertIsNotNone(res)
							else:
								self.assertIsNone(res)
								self.assertIn(self.site.error["error"]["code"], ("NOT_PERMITTED", "ALREADY_DONE"))

							# mark_posted
							self.row(pid).update(status=status, workflow_state=status)
							res = self.call(calendar.post_mark_posted, post_id=pid)
							if "mark_posted" in actions:
								if res is None:
									self.assertNotEqual(self.site.error["error"]["code"], "NOT_PERMITTED")
							elif status in ("Draft", "Checked", "Scheduled", "Failed") and (
								mode == "By system" or who == "kareem" or (who == "reem" and channel != "Story")
							):
								self.assertIsNone(res)
								self.assertEqual(self.site.error["error"]["code"], "NOT_PERMITTED")


if __name__ == "__main__":
	unittest.main()
