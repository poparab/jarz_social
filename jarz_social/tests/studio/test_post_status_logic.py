"""The one status of a post and the rules behind it (API_CONTRACT 1.12): ``post_state`` for every state and its order,
``calendar.post_approve_all``, the stage that follows the posts, Feed goes everywhere, and the two one-time patches."""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import calendar, today
from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic
from jarz_social.patches import feed_everywhere, restage_pieces_by_posts
from jarz_social.services.studio import approval, gate, lifecycle, post_rules, post_state, scheduling, stage_rules
from jarz_social.services.studio.errors import StudioGateError
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

NOW = datetime(2026, 11, 25, 14, 0, 0)
FUTURE = datetime(2026, 11, 27, 20, 0, 0)


def post(**kw):
	base = {"status": "Draft", "slot_time": FUTURE, "approval_hash": None, "content_hash": "h", "studio_fail_kind": None, "posting_mode": "By system"}
	base.update(kw)
	return base


def approved(**kw):
	return post(status="Scheduled", approval_hash="h", content_hash="h", **kw)


def state(p, stage="Approved", now=NOW):
	return post_state.derive(p, stage, now)["state"]


class TestDerivedState(unittest.TestCase):
	def test_a_published_post_is_posted_whatever_its_piece_says(self):
		for stage in (None, "Idea", "In review", "Read"):
			self.assertEqual(state(post(status="Published"), stage), "posted")

	def test_cancelled_and_publishing_come_before_everything_else(self):
		self.assertEqual(state(post(status="Cancelled", slot_time=datetime(2026, 1, 1)), "Idea"), "wont_post")
		self.assertEqual(state(post(status="Publishing", slot_time=datetime(2026, 1, 1)), "To edit"), "sending")

	def test_a_slot_more_than_the_grace_ago_is_missed_whatever_the_status_or_the_stage(self):
		old = datetime(2026, 11, 25, 10, 59)  # 3 h 1 min before NOW
		for status in ("Draft", "Checked", "Scheduled", "Failed"):
			for stage in ("To edit", "In review", "Approved", None):
				self.assertEqual(state(post(status=status, slot_time=old), stage), "missed", (status, stage))
		self.assertNotEqual(state(approved(slot_time=datetime(2026, 11, 25, 11, 1))), "missed")  # 2 h 59 min: still inside the grace

	def test_a_post_the_publisher_marked_missed_is_missed_until_its_slot_moves_to_the_future(self):
		self.assertEqual(state(post(status="Failed", studio_fail_kind="Missed", slot_time=datetime(2026, 11, 25, 13, 0))), "missed")
		self.assertEqual(state(post(status="Failed", studio_fail_kind="Missed", slot_time=FUTURE)), "needs_approval")  # a new plan waits for Approve

	def test_a_failed_send_inside_the_grace_is_failed(self):
		self.assertEqual(state(post(status="Failed", studio_fail_kind="Error", slot_time=datetime(2026, 11, 25, 13, 0))), "failed")
		self.assertEqual(state(post(status="Failed", studio_fail_kind="Refused")), "failed")

	def test_a_piece_still_being_made_makes_the_post_being_made_and_carries_the_stage(self):
		for stage in ("Idea", "Script", "To shoot", "To edit"):
			d = post_state.derive(approved(), stage, NOW)
			self.assertEqual((d["state"], d["params"]), ("being_made", {"stage": stage}))

	def test_a_piece_in_review_needs_approval_even_if_the_post_looks_approved(self):
		d = post_state.derive(approved(), "In review", NOW)
		self.assertEqual((d["state"], d["key"]), ("needs_approval", "pstate.needs_piece"))

	def test_an_approved_piece_with_a_post_that_is_not_approved_needs_approval_on_the_post(self):
		for stage in ("Approved", "Scheduled", "Posted", "Read"):
			for status in ("Draft", "Checked"):
				d = post_state.derive(post(status=status), stage, NOW)
				self.assertEqual((d["state"], d["key"]), ("needs_approval", "pstate.needs_post"), (stage, status))

	def test_a_post_changed_after_its_approval_needs_approval_again(self):
		self.assertEqual(state(post(status="Scheduled", approval_hash="old", content_hash="new")), "needs_approval")
		self.assertEqual(state(post(status="Scheduled", approval_hash=None, content_hash="new")), "needs_approval")

	def test_an_approved_post_of_an_approved_piece_is_scheduled(self):
		for stage in ("Approved", "Scheduled", "Posted", "Read"):  # a piece at Read with a new scheduled post is legitimate
			self.assertEqual(state(approved(), stage), "scheduled", stage)

	def test_an_approved_post_whose_slot_only_just_passed_is_still_scheduled(self):
		self.assertEqual(state(approved(slot_time=datetime(2026, 11, 25, 13, 0))), "scheduled")

	def test_a_by_hand_post_says_who_it_waits_for(self):
		self.assertEqual(post_state.derive(approved(posting_mode="By hand"), "Approved", NOW)["key"], "pstate.scheduled_by_hand")

	def test_a_post_with_no_piece_reads_from_the_post_alone(self):
		self.assertEqual(state(approved(), None), "scheduled")
		d = post_state.derive(post(), None, NOW)
		self.assertEqual((d["state"], d["key"]), ("needs_approval", "pstate.needs_post_alone"))

	def test_the_raw_draft_and_checked_words_never_come_out(self):
		for status in ("Draft", "Checked", "Scheduled", "Failed", "Publishing", "Published", "Cancelled"):
			for stage in (None, "Idea", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read"):
				self.assertIn(state(post(status=status), stage), post_state.STATES)

	def test_every_reason_line_has_both_languages(self):
		from jarz_social.services.studio import words

		for key in {f"pstate.{s}" for s in post_state.STATES} | {"pstate.needs_piece", "pstate.needs_post", "pstate.needs_post_alone", "pstate.scheduled_by_hand"}:
			for lang in ("en", "ar"):
				self.assertTrue(words.say(key, lang, stage="To edit"), (key, lang))

	def test_where_label(self):
		for channel in post_rules.FEED_CHANNELS:
			self.assertEqual(post_state.where_of(channel), "Feed")
		self.assertEqual(post_state.where_of("Trial reel"), "Trial reel")
		self.assertEqual(post_state.where_of("Trial reel → feed"), "Trial reel")
		self.assertEqual(post_state.where_of("Story"), "Story")
		self.assertEqual(post_state.where_of("TikTok"), "TikTok only")
		self.assertIsNone(post_state.where_of(None))


class Base(unittest.TestCase):
	def setUp(self):
		p = mock.patch.object(frappe, "flags", SimpleNamespace(), create=True)
		p.start()
		self.addCleanup(p.stop)
		self.w = World(self)
		self.site = self.w.site
		self.login("abdelrahman")
		self._n = 0

	def login(self, who, mode="Live"):
		self.site.login(USERS[who], ROLES[who], mode)

	def call(self, fn, **kw):
		self._n += 1
		kw.setdefault("request_id", f"r-{id(self)}-{self._n}")
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)
		return self.site.error["error"]

	def row(self, name):
		return self.site.row("Social Post", name)


class TestStateOnTheWire(Base):
	def test_a_post_of_a_piece_in_review_reads_waiting_for_the_piece_and_says_where_it_goes(self):
		out = self.call(calendar.post_get, post_id="SP-2026-00224")
		assert_matches_shape(out, "calendar.post_get")
		self.assertEqual((out["post_state"], out["where"], out["post_stage"]), ("needs_approval", "Feed", None))
		self.assertEqual(out["post_reason"], "Waiting for Approve on the piece")

	def test_every_wire_with_a_post_carries_the_state(self):
		rng = self.call(calendar.range, from_date="2026-11-01", to_date="2026-12-31")
		self.assertTrue(rng["posts"])
		for p in rng["posts"]:
			self.assertIn(p["post_state"], post_state.STATES)
			self.assertTrue(p["post_reason"])
			self.assertNotIn(p["post_reason"], ("Draft", "Checked"))

	def test_the_stage_word_comes_with_a_post_being_made(self):
		self.site.row("Studio Piece", "PC-00188")["stage"] = "To edit"
		out = self.call(calendar.post_get, post_id="SP-2026-00224")
		self.assertEqual((out["post_state"], out["post_stage"]), ("being_made", "To edit"))
		self.assertEqual(out["post_reason"], "Being made · To edit")

	def test_an_approved_piece_with_a_draft_post_waits_on_the_post_and_an_approved_post_is_scheduled(self):
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Approved"
		self.assertEqual(self.call(calendar.post_get, post_id="SP-2026-00224")["post_state"], "needs_approval")
		self.row("SP-2026-00224").update(status="Scheduled", workflow_state="Scheduled", approval_hash="h", content_hash="h")
		out = self.call(calendar.post_get, post_id="SP-2026-00224")
		self.assertEqual((out["post_state"], out["status"]), ("scheduled", "Scheduled"))

	def test_a_slot_that_passed_long_ago_reads_missed_on_the_calendar(self):
		self.row("SP-2026-00224").update(slot_time=datetime(2026, 11, 25, 9, 0))
		self.assertEqual(self.call(calendar.post_get, post_id="SP-2026-00224")["post_state"], "missed")

	def test_the_day_view_and_the_lines_of_a_post_carry_the_state(self):
		out = self.call(today.get, date="2026-11-27")
		lines = [l for b in out["blocks"] for l in b["lines"] if l["kind"] == "post"]
		self.assertTrue(lines)
		for l in lines:
			self.assertIn(l["post_state"], post_state.STATES)
			self.assertIsNotNone(l["post_reason"])


def _approve_effect(site, version="PC-00188-v1", piece="PC-00188"):
	def run(v, actor=None):
		site.row("Studio Version", version).update(review_outcome="Approved", reviewed_by="abdelrahman")
		site.row("Studio Piece", piece)["stage"] = "Approved"
		return {"version": version}

	return run


def _advance_effect(site, name="SP-2026-00224"):
	def run(post_name):
		site.row("Social Post", name).update(status="Scheduled", workflow_state="Scheduled", approval_hash="h", content_hash="h")
		return scheduling.SCHEDULED

	return run


class TestApproveAll(Base):
	def patched(self, approve=None, advance=None):
		approve = approve or mock.MagicMock(side_effect=_approve_effect(self.site))
		advance = advance or mock.MagicMock(side_effect=_advance_effect(self.site))
		for target, m in (("jarz_social.services.studio.approval.approve", approve), ("jarz_social.services.studio.scheduling.advance", advance)):
			p = mock.patch(target, m)
			p.start()
			self.addCleanup(p.stop)
		return approve, advance

	def test_a_piece_in_review_is_approved_first_then_the_post_in_one_action(self):
		order = []
		approve, advance = self.patched()
		approve.side_effect = lambda *a, **k: (order.append("piece"), _approve_effect(self.site)(*a))[1]
		advance.side_effect = lambda *a, **k: (order.append("post"), _advance_effect(self.site)(*a))[1]
		out = self.call(calendar.post_approve_all, post_id="SP-2026-00224")
		assert_matches_shape(out, "calendar.post_approve_all")
		self.assertEqual(order, ["piece", "post"])
		self.assertEqual(approve.call_args[0][0], "PC-00188-v1")
		self.assertEqual((out["post_state"], out["status"]), ("scheduled", "Scheduled"))

	def test_an_approved_piece_goes_straight_to_the_posts_own_approval(self):
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Approved"
		approve, advance = self.patched()
		out = self.call(calendar.post_approve_all, post_id="SP-2026-00224")
		approve.assert_not_called()
		advance.assert_called_once_with("SP-2026-00224")
		self.assertEqual(out["post_state"], "scheduled")

	def test_only_the_founder_can_do_it(self):
		approve, advance = self.patched()
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.assertIsNone(self.call(calendar.post_approve_all, post_id="SP-2026-00224"))
			self.assertEqual(self.site.error["error"]["code"], "NOT_PERMITTED", who)
		approve.assert_not_called()
		advance.assert_not_called()

	def test_a_piece_still_being_made_is_refused_in_plain_words_and_nothing_changes(self):
		self.site.row("Studio Piece", "PC-00188")["stage"] = "To edit"
		approve, advance = self.patched()
		e = self.refused("GATE_FAILED", calendar.post_approve_all, post_id="SP-2026-00224")
		self.assertIn("still being made", e["message"])
		approve.assert_not_called()
		advance.assert_not_called()

	def test_the_version_gate_of_the_piece_is_not_bypassed(self):
		approve, advance = self.patched(approve=mock.MagicMock(side_effect=StudioGateError([gate.problem("reading_missing", "The reading is missing.")])))
		e = self.refused("GATE_FAILED", calendar.post_approve_all, post_id="SP-2026-00224")
		self.assertEqual(e["problems"][0]["code"], "reading_missing")
		advance.assert_not_called()
		self.assertEqual(self.row("SP-2026-00224")["status"], "Draft")

	def test_a_failed_pre_flight_leaves_the_post_a_draft_and_says_why(self):
		self.row("SP-2026-00224")["preflight_report"] = "### Must fix\n- **Caption** has 9 hashtags.\n"
		approve, advance = self.patched(advance=mock.MagicMock(return_value=scheduling.FAILED))
		e = self.refused("GATE_FAILED", calendar.post_approve_all, post_id="SP-2026-00224")
		self.assertEqual(e["problems"][0]["message"], "Caption has 9 hashtags.")
		self.assertEqual(self.row("SP-2026-00224")["status"], "Draft")

	def test_a_post_with_no_slot_is_refused(self):
		self.row("SP-2026-00224")["slot_time"] = None
		self.patched()
		self.assertEqual(self.refused("VALIDATION", calendar.post_approve_all, post_id="SP-2026-00224")["field"], "slot_time")

	def test_a_post_that_is_already_approved_is_already_done(self):
		self.row("SP-2026-00224").update(status="Scheduled", approval_hash="h", content_hash="h")
		approve, advance = self.patched()
		self.refused("ALREADY_DONE", calendar.post_approve_all, post_id="SP-2026-00224")
		approve.assert_not_called()

	def test_a_post_that_went_out_was_cancelled_or_failed_is_not_approved_again(self):
		approve, advance = self.patched()
		for status, code in (("Published", "ALREADY_DONE"), ("Cancelled", "GATE_FAILED"), ("Publishing", "GATE_FAILED"), ("Failed", "GATE_FAILED")):
			self.row("SP-2026-00224")["status"] = status
			self.refused(code, calendar.post_approve_all, post_id="SP-2026-00224")
		advance.assert_not_called()


class TestMissedGetsANewTime(Base):
	def missed(self):
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Approved"
		self.site.row("Studio Version", "PC-00188-v1").update(review_outcome="Approved", reviewed_by="abdelrahman")
		self.row("SP-2026-00224").update(
			status="Failed", workflow_state="Failed", studio_fail_kind="Missed", slot_time=datetime(2026, 11, 25, 9, 0),
			approval_hash="h", content_hash="h", approved_by="abdelrahman", last_error="Missed: ...",
		)  # fmt: skip

	def test_a_missed_post_moved_to_the_future_goes_back_to_draft_and_waits_for_approve(self):
		self.missed()
		self.login("ali")
		out = self.call(calendar.post_move, post_id="SP-2026-00224", slot_time="2026-11-28T20:00:00+02:00")["post"]
		self.assertEqual((out["status"], out["post_state"]), ("Draft", "needs_approval"))
		self.assertEqual(self.row("SP-2026-00224")["last_error"], None)

	def test_the_founder_can_approve_a_missed_post_that_was_moved(self):
		self.missed()
		self.row("SP-2026-00224")["slot_time"] = FUTURE
		approve = mock.MagicMock(side_effect=_advance_effect(self.site))
		with mock.patch("jarz_social.services.studio.scheduling.advance", approve):
			out = self.call(calendar.post_approve_all, post_id="SP-2026-00224")
		self.assertEqual(out["post_state"], "scheduled")

	def test_a_missed_post_that_was_not_moved_asks_for_a_new_time(self):
		self.missed()
		e = self.refused("GATE_FAILED", calendar.post_approve_all, post_id="SP-2026-00224")
		self.assertIn("new time", e["message"])


class TestStageFollowsPosts(unittest.TestCase):
	def test_only_an_approved_post_makes_a_plan_live(self):
		for mode in ("By hand", "By system"):
			for status in ("Draft", "Checked"):
				self.assertFalse(gate.live_dated_post([post(status=status, posting_mode=mode)], None), (mode, status))
			for status in ("Scheduled", "Publishing", "Failed"):
				self.assertTrue(gate.live_dated_post([post(status=status, posting_mode=mode)], None), (mode, status))
		self.assertFalse(gate.live_dated_post([post(status="Failed", studio_fail_kind="Missed")], None))
		self.assertFalse(gate.live_dated_post([post(status="Cancelled")], None))

	def test_an_approved_piece_with_an_approved_future_post_is_scheduled_and_goes_back_when_it_is_gone(self):
		def derive(posts, stage):
			facts = {"version": {"name": "v1", "review_outcome": "Approved"}, "posts": posts, "any_approved": True, "shots": []}
			return stage_rules.derive_stage({"stage": stage, "name": "PC"}, facts)

		self.assertEqual(derive([approved(studio_version="v1")], "Approved"), "Scheduled")
		self.assertEqual(derive([post(studio_version="v1")], "Approved"), "Approved")
		self.assertEqual(derive([post(status="Cancelled", studio_version="v1")], "Scheduled"), "Approved")
		self.assertEqual(derive([post(status="Failed", studio_fail_kind="Missed", studio_version="v1")], "Scheduled"), "Approved")
		self.assertEqual(derive([post(status="Published", studio_version="v1")], "Scheduled"), "Posted")
		self.assertEqual(derive([post(status="Published", studio_version="v1")], "Read"), "Read")  # never out of Read

	def test_a_piece_at_read_stays_read_with_a_new_post_scheduled(self):
		facts = {"version": {"name": "v1", "review_outcome": "Approved"}, "posts": [approved(studio_version="v1"), post(status="Published", studio_version="v1")], "any_approved": True, "shots": []}
		self.assertEqual(stage_rules.derive_stage({"stage": "Read", "name": "PC"}, facts), "Read")

	def test_a_manual_move_to_scheduled_or_posted_is_refused_with_a_plain_message(self):
		founder = {"roles": ["Studio Founder"], "person": "abdelrahman"}
		piece = {"stage": "Approved", "name": "PC-1", "format": "reel"}
		for to in ("Scheduled", "Posted", "Read"):
			problems = lifecycle.move_problems(piece, to, founder, {})
			self.assertEqual(problems[0]["code"], "comes_by_itself", to)
			self.assertTrue(problems[0]["message"], to)


class TestSendingBack(Base):
	def test_sending_an_approved_piece_back_withdraws_its_approved_posts_to_draft(self):
		s = self.site
		s.row("Studio Piece", "PC-00188").update(stage="Scheduled")
		s.row("Studio Version", "PC-00188-v1").update(review_outcome="Fix", review_reason="cut it")
		self.row("SP-2026-00224").update(status="Scheduled", workflow_state="Scheduled", approval_hash="h", content_hash="h", approved_by="abdelrahman")
		s.add("Social Post", name="SP-OTHER", studio_piece="PC-00188", studio_version="PC-00188-OLD", studio_channel="Story", slot_time=FUTURE,
			status="Scheduled", workflow_state="Scheduled", approval_hash="x", content_hash="x", approved_by="abdelrahman", posting_mode="By hand")  # fmt: skip
		s.add("Social Post", name="SP-OUT", studio_piece="PC-00188", studio_channel="Feed reel", slot_time=datetime(2026, 11, 20), status="Published", workflow_state="Published", posting_mode="By system")
		piece = {"name": "PC-00188", "stage": "Scheduled"}
		with mock.patch.object(lifecycle, "_notify_stage_change"), mock.patch.object(lifecycle, "_write_piece"):
			lifecycle._apply_stage(piece, {"version": {"review_outcome": "Fix", "review_reason": "cut it"}}, "To edit")
		self.assertEqual(self.row("SP-2026-00224")["status"], "Draft")
		self.assertEqual((self.row("SP-OTHER")["status"], self.row("SP-OTHER")["approval_hash"]), ("Draft", None))  # whatever its version
		self.assertEqual(self.row("SP-OUT")["status"], "Published")

	def test_moving_forward_leaves_the_posts_alone(self):
		self.row("SP-2026-00224").update(status="Scheduled", approval_hash="h", content_hash="h")
		with mock.patch.object(lifecycle, "_notify_stage_change"), mock.patch.object(lifecycle, "_write_piece"):
			lifecycle._apply_stage({"name": "PC-00188", "stage": "Approved"}, {}, "Scheduled")
		self.assertEqual(self.row("SP-2026-00224")["status"], "Scheduled")


class TestMissedRestagesThePiece(Base):
	def test_a_scheduled_piece_whose_only_post_was_missed_goes_back_to_approved(self):
		from jarz_social.services.studio.publish import schedule

		s = self.site
		s.row("Studio Piece", "PC-00188").update(stage="Scheduled")
		s.row("Studio Version", "PC-00188-v1").update(review_outcome="Approved")
		self.row("SP-2026-00224").update(status="Scheduled", workflow_state="Scheduled", approval_hash="h", content_hash="h", slot_time=datetime(2026, 11, 25, 9, 0))
		with mock.patch.object(schedule, "resume"), mock.patch.object(schedule, "tell"), mock.patch.object(schedule.config, "grace_hours", return_value=3.0), mock.patch.object(lifecycle, "_notify_stage_change"):
			self.assertTrue(schedule.mark_missed("SP-2026-00224", 3.0))
		self.assertEqual(self.row("SP-2026-00224")["status"], "Failed")
		self.assertEqual(s.row("Studio Piece", "PC-00188")["stage"], "Approved")

	def test_a_failure_while_restaging_never_stops_the_tick(self):
		from jarz_social.services.studio.publish import schedule

		self.row("SP-2026-00224").update(status="Scheduled", workflow_state="Scheduled")
		with mock.patch.object(schedule, "resume"), mock.patch.object(schedule, "tell"), mock.patch.object(lifecycle, "restage", side_effect=RuntimeError("boom")), mock.patch.object(schedule, "_log"):
			self.assertTrue(schedule.mark_missed("SP-2026-00224", 3.0))


class TestFeedGoesEverywhere(unittest.TestCase):
	def test_every_feed_channel_targets_instagram_and_tiktok_and_never_facebook(self):
		for channel in post_rules.FEED_CHANNELS:
			f = post_rules.channel_fields(channel)
			self.assertEqual((f["post_to_instagram"], f["post_to_tiktok"], f["post_to_facebook"]), (1, 1, 0), channel)
		self.assertEqual(post_rules.channel_fields("Story")["post_to_tiktok"], 0)

	def test_the_tiktok_part_is_not_in_the_content_hash(self):
		values = {"post_type": "Reel", "caption": "x", "post_to_instagram": 1, "post_to_facebook": 0, "slot_time": FUTURE}
		self.assertNotIn("post_to_tiktok", logic.HASH_FIELDS)
		self.assertEqual(logic.compute_content_hash(values, ["u"]), logic.compute_content_hash({**values, "post_to_tiktok": 1}, ["u"]))

	def posts(self):
		def p(name, piece, channel, status="Scheduled", tiktok=0, slot="2026-12-01 20:00:00", **kw):
			return {"name": name, "studio_piece": piece, "studio_channel": channel, "status": status, "slot_time": slot, "post_to_tiktok": tiktok, "tiktok_status": "", "tiktok_publish_id": None, **kw}

		return [
			p("a-reel", "PC-1", "Feed reel"),
			p("b-static", "PC-2", "Feed static", status="Draft"),
			p("c-carousel", "PC-3", "Feed carousel"),
			p("d-trial", "PC-4", "Trial reel"),
			p("e-story", "PC-5", "Story"),
			p("f-feed-after-trial", "PC-6", "Feed reel", slot="2026-12-05 20:00:00"),
			p("f-trial", "PC-6", "Trial reel", tiktok=1, status="Published", slot="2026-12-01 18:00:00"),
			p("g-published", "PC-7", "Feed reel", status="Published"),
			p("h-cancelled", "PC-8", "Feed reel", status="Cancelled"),
			p("i-has", "PC-9", "Feed reel", tiktok=1),
			p("j-first", "PC-10", "Feed reel", slot="2026-12-02 20:00:00"),
			p("j-second", "PC-10", "Feed static", slot="2026-12-09 20:00:00"),
			p("k-past", "PC-11", "Feed reel", slot="2026-11-01 20:00:00"),
			p("l-no-piece", None, "Feed reel"),
		]

	def test_the_plan_gives_each_feed_post_the_part_once_per_piece(self):
		plan = dict(post_rules.plan_feed_tiktok(self.posts()))
		self.assertEqual(
			sorted(plan), ["a-reel", "b-static", "c-carousel", "j-first", "k-past", "l-no-piece"]
		)
		self.assertEqual(plan["b-static"], "By hand")  # a static or carousel starts by hand, as a new post does
		self.assertEqual(plan["a-reel"], "")
		# trials, stories, posts that went out or were cancelled, and a piece that already has the part are left alone
		for name in ("d-trial", "e-story", "f-feed-after-trial", "g-published", "h-cancelled", "i-has", "j-second"):
			self.assertNotIn(name, plan)

	def test_it_is_idempotent(self):
		posts = self.posts()
		for name, status in post_rules.plan_feed_tiktok(posts):
			next(p for p in posts if p["name"] == name).update(post_to_tiktok=1, tiktok_status=status)
		self.assertEqual(post_rules.plan_feed_tiktok(posts), [])


class TestFeedEverywherePatch(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		for name, piece, channel, status in (
			("SP-1", "PC-1", "Feed reel", "Scheduled"), ("SP-2", "PC-1", "Feed static", "Draft"), ("SP-3", "PC-2", "Trial reel", "Scheduled"),
			("SP-4", "PC-3", "Story", "Scheduled"), ("SP-5", "PC-4", "Feed reel", "Published"),
		):
			self.site.add(
				"Social Post", name=name, studio_piece=piece, studio_channel=channel, status=status, workflow_state=status,
				slot_time=datetime(2026, 12, 1, 20), post_to_tiktok=0, tiktok_status="", tiktok_publish_id=None,
				approval_hash="ah" if status == "Scheduled" else None, content_hash="ah", caption="c", modified=datetime(2026, 11, 20),
			)  # fmt: skip

	def tiktok(self):
		return {r["name"]: r["post_to_tiktok"] for r in self.site.rows("Social Post")}

	def test_the_patch_sets_the_part_once_per_piece_keeps_every_approval_and_a_second_run_changes_nothing(self):
		before = {r["name"]: (r["status"], r["approval_hash"], r["content_hash"], r["modified"]) for r in self.site.rows("Social Post")}
		feed_everywhere.execute()
		self.assertEqual(self.tiktok(), {"SP-1": 1, "SP-2": 0, "SP-3": 0, "SP-4": 0, "SP-5": 0})  # SP-2: PC-1 already goes to TikTok through SP-1
		self.assertEqual(before, {r["name"]: (r["status"], r["approval_hash"], r["content_hash"], r["modified"]) for r in self.site.rows("Social Post")})
		feed_everywhere.execute()
		self.assertEqual(self.tiktok(), {"SP-1": 1, "SP-2": 0, "SP-3": 0, "SP-4": 0, "SP-5": 0})

	def test_a_static_takes_the_by_hand_mark(self):
		self.site.row("Social Post", "SP-1")["status"] = "Cancelled"
		feed_everywhere.execute()
		self.assertEqual((self.site.row("Social Post", "SP-2")["post_to_tiktok"], self.site.row("Social Post", "SP-2")["tiktok_status"]), (1, "By hand"))


class TestRestagePatch(unittest.TestCase):
	def plan(self, pieces, posts, outcomes=None):
		return restage_pieces_by_posts.plan(pieces, posts, outcomes or {"v1": "Approved"})

	def pc(self, name="PC-1", stage="Approved", **kw):
		return {"name": name, "stage": stage, "current_version": "v1", "parked": None, "archived": 0, **kw}

	def test_each_kind_of_change(self):
		pieces = [
			self.pc("PC-1", "Approved"), self.pc("PC-2", "Scheduled"), self.pc("PC-3", "Scheduled"), self.pc("PC-4", "Approved"),
			self.pc("PC-5", "Posted"), self.pc("PC-6", "Read"), self.pc("PC-7", "Scheduled", parked="why"), self.pc("PC-8", "Approved"),
		]
		posts = [
			post(name="a", studio_piece="PC-1", status="Published", studio_version="v1"),   # Approved with a Published post -> Posted
			post(name="b", studio_piece="PC-2", status="Draft", studio_version="v1"),       # Scheduled, nothing approved -> Approved
			post(name="c", studio_piece="PC-3", status="Scheduled", studio_version="v1"),   # Scheduled and live -> stays
			post(name="d", studio_piece="PC-4", status="Scheduled", studio_version="v1"),   # Approved and live -> Scheduled
			post(name="e", studio_piece="PC-5", status="Cancelled", studio_version="v1"),   # Posted with nothing published -> Approved
			post(name="f", studio_piece="PC-6", status="Draft", studio_version="v1"),       # Read: never moved
			post(name="g", studio_piece="PC-7", status="Draft", studio_version="v1"),       # parked: never moved
		]
		out = {n: (old, new) for n, old, new in self.plan(pieces, posts)}
		self.assertEqual(out, {"PC-1": ("Approved", "Posted"), "PC-2": ("Scheduled", "Approved"), "PC-4": ("Approved", "Scheduled"), "PC-5": ("Posted", "Approved")})
		self.assertEqual(restage_pieces_by_posts.counts(self.plan(pieces, posts)), {"Approved -> Posted": 1, "Scheduled -> Approved": 1, "Approved -> Scheduled": 1, "Posted -> Approved": 1})

	def test_an_approved_piece_is_only_scheduled_when_its_version_is_approved(self):
		pieces = [self.pc("PC-1", "Approved")]
		posts = [post(studio_piece="PC-1", status="Scheduled", studio_version="v1")]
		self.assertEqual(self.plan(pieces, posts, {"v1": None}), [])

	def test_the_patch_writes_the_stage_and_a_second_run_changes_nothing(self):
		site = FakeSite(self)
		site.add("Studio Piece", name="PC-1", stage="Scheduled", current_version="v1", parked=None, archived=0)
		site.add("Studio Version", name="v1", piece="PC-1", review_outcome="Approved")
		site.add("Social Post", name="SP-1", studio_piece="PC-1", studio_version="v1", status="Draft", slot_time=FUTURE, posting_mode="By system", studio_fail_kind=None)
		restage_pieces_by_posts.execute()
		self.assertEqual(site.row("Studio Piece", "PC-1")["stage"], "Approved")
		self.assertEqual(site.row("Social Post", "SP-1")["status"], "Draft")  # posts are never touched
		restage_pieces_by_posts.execute()
		self.assertEqual(site.row("Studio Piece", "PC-1")["stage"], "Approved")


if __name__ == "__main__":
	unittest.main()
