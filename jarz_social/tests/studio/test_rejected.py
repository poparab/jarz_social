"""Rejected (API_CONTRACT 1.13): a terminal piece stage, what it blocks, how it hides, and Paid mode."""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace

from jarz_social.api.studio import calendar, pieces, versions
from jarz_social.services.studio import lifecycle, rejected
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

REASON = "Founder / co-founder trial footage: never used (Abdelrahman, 10 Dec 2026)"


class RejectedCase(unittest.TestCase):
	def setUp(self):
		import frappe

		old = getattr(frappe, "flags", None)  # the stub has none (or None); the real frappe always has them
		frappe.flags = SimpleNamespace(in_studio_service=False, in_import_studio=False, in_studio_unreject=False)
		self.addCleanup(lambda: setattr(frappe, "flags", old))
		self.w = World(self)
		self.site = self.w.site

	def login(self, who):
		self.site.login(USERS[who], ROLES[who])

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)

	def reject(self, piece="PC-00163"):
		self.login("ali")
		out = self.call(pieces.reject, piece_id=piece, reason=REASON, request_id=f"r-{piece}")
		self.assertIsNotNone(out, self.site.error)
		return out


class TestReject(RejectedCase):
	def test_the_lead_rejects_with_a_reason(self):
		out = self.reject()
		assert_matches_shape(out, "pieces.reject")
		self.assertEqual(out["stage"], "Rejected")
		self.assertEqual(out["rejected"], REASON)
		self.assertEqual(out["next_moves"], [])
		self.assertEqual(out["actions"], [])  # the lead cannot un-reject
		self.login("abdelrahman")
		self.assertEqual(self.call(pieces.get, piece_id="PC-00163")["actions"], ["unreject"])

	def test_a_reason_is_required_and_only_the_lead_and_founder_reject(self):
		self.login("ali")
		self.refused("VALIDATION", pieces.reject, piece_id="PC-00163", reason="  ", request_id="a")
		self.login("kareem")
		self.refused("NOT_PERMITTED", pieces.reject, piece_id="PC-00163", reason="x", request_id="b")
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["stage"], "In review")

	def test_rejecting_twice_is_already_done(self):
		self.reject()
		self.refused("ALREADY_DONE", pieces.reject, piece_id="PC-00163", reason="again", request_id="r2")

	def test_unpublished_posts_are_cancelled_with_the_reason_and_published_ones_stay(self):
		self.site.add("Social Post", name="SP-OUT", studio_piece="PC-00163", studio_version="PC-00163-v2",
			studio_channel="Feed static", slot_time=datetime(2026, 11, 20, 13), status="Published",
			workflow_state="Published", modified=datetime(2026, 11, 20))  # fmt: skip
		self.site.row("Social Post", "SP-2026-00218")["workflow_state"] = "Draft"
		self.reject()
		cancelled = self.site.row("Social Post", "SP-2026-00218")
		self.assertEqual(cancelled["status"], "Cancelled")
		self.assertIn(REASON, cancelled["skip_reason"])
		self.assertEqual(self.site.row("Social Post", "SP-OUT")["status"], "Published")
		self.assertEqual(self.site.row("Social Post", "SP-2026-00224")["status"], "Draft")  # another piece

	def test_its_library_files_go_to_retired(self):
		self.site.add("Studio Asset", name="AST-RAW", title="The shot", kind="Clip", media="MED-000000100",
			status="New", archived=0, hidden=0, creation=datetime(2026, 11, 1))  # fmt: skip
		self.reject()
		self.assertEqual(self.site.row("Studio Asset", "AST-RAW")["status"], "Retired")
		self.assertEqual(self.site.row("Studio Asset", "AST-1")["status"], "New")  # not this piece's

	def test_only_the_founder_unrejects_with_a_reason(self):
		self.reject()
		self.login("ali")
		self.refused("NOT_PERMITTED", pieces.unreject, piece_id="PC-00163", reason="back", request_id="u1")
		self.login("abdelrahman")
		self.refused("VALIDATION", pieces.unreject, piece_id="PC-00163", reason="", request_id="u2")
		out = self.call(pieces.unreject, piece_id="PC-00163", reason="Back for December", request_id="u3")
		assert_matches_shape(out, "pieces.unreject")
		self.assertEqual(out["stage"], "In review")
		self.assertIsNone(out["rejected"])
		self.refused("ALREADY_DONE", pieces.unreject, piece_id="PC-00163", reason="again", request_id="u4")


class TestBlocks(RejectedCase):
	def setUp(self):
		super().setUp()
		self.reject()

	def gate(self, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, "GATE_FAILED")
		self.assertEqual(self.site.error["error"]["problems"][0]["code"], "rejected")

	def test_no_move_park_unpark_edit_or_assign(self):
		self.gate(pieces.move, piece_id="PC-00163", to="Idea", reason="x", request_id="m")
		self.gate(pieces.park, piece_id="PC-00163", reason="x", request_id="p")
		self.gate(pieces.unpark, piece_id="PC-00163", request_id="q")
		self.gate(pieces.update, piece_id="PC-00163", fields={"title": "New"})
		self.gate(pieces.assign, piece_id="PC-00163", assignee_team="claude")

	def test_the_founder_cannot_approve_fix_or_clear_its_version(self):
		self.login("abdelrahman")
		for fn, kw in ((versions.approve, {}), (versions.fix, {"reason": "x"}), (versions.clear_review, {})):
			out = self.call(fn, version_id="PC-00163-v2", request_id="v", **kw)
			self.assertIsNone(out)
			self.assertEqual(self.site.error["error"]["code"], "GATE_FAILED")

	def test_no_new_version(self):
		self.login("ali")
		out = self.call(versions.add, piece_id="PC-00163", kind="static", media_ids=["MED-000000100"], request_id="a")
		self.assertIsNone(out)
		self.assertEqual(self.site.error["error"]["code"], "GATE_FAILED")

	def test_the_stage_never_leaves_rejected_except_through_unreject(self):
		errs = rejected.stage_change_errors("Rejected", "Idea", False, False)
		self.assertEqual(len(errs), 1)
		self.assertEqual(rejected.stage_change_errors("Rejected", "Idea", True, False), [])
		self.assertEqual(rejected.stage_change_errors("Rejected", "Idea", False, True), [])  # the importer
		self.assertEqual(rejected.stage_change_errors("Idea", "Rejected", False, False), [])

	def test_the_machine_never_restages_it(self):
		self.assertIsNone(lifecycle.restage("PC-00163"))
		self.assertIsNone(lifecycle.verify_stage("PC-00163"))
		self.assertEqual(lifecycle.allowed_moves({"stage": "Rejected"}, ["Studio Founder"]), [])
		problems = lifecycle.move_problems({"stage": "Rejected"}, "Idea", ["Studio Founder"])
		self.assertEqual(problems[0]["code"], "rejected")

	def test_a_post_of_a_rejected_piece_is_never_created_moved_or_planned_again(self):
		new = {"studio_piece": "PC-00163", "slot_time": datetime(2026, 12, 2), "workflow_state": "Draft"}
		self.assertTrue(rejected.post_errors(True, None, new))
		before = {"studio_piece": "PC-00163", "slot_time": datetime(2026, 12, 1), "workflow_state": "Cancelled"}
		self.assertTrue(rejected.post_errors(False, before, {**before, "slot_time": datetime(2026, 12, 2)}))
		self.assertTrue(rejected.post_errors(False, before, {**before, "workflow_state": "Scheduled"}))
		self.assertEqual(rejected.post_errors(False, before, dict(before)), [])  # a save that changes none of it
		published = {**before, "workflow_state": "Publishing"}
		self.assertEqual(rejected.post_errors(False, published, {**published, "workflow_state": "Published"}), [])
		self.assertEqual(rejected.post_errors(False, {**before, "workflow_state": "Draft"}, {**before, "workflow_state": "Cancelled"}), [])

	def test_the_controller_guards_refuse_a_verdict_a_gate_check_a_version_and_an_ad(self):
		from jarz_social.services.studio.errors import StudioGateError

		with self.assertRaises(StudioGateError):
			rejected.refuse_if_rejected("PC-00163")
		rejected.refuse_if_rejected("PC-00188")  # another piece is fine
		rejected.refuse_if_rejected(None)
		from jarz_social.services.studio import flags

		self.site  # the importer is never stopped
		import frappe

		frappe.flags.in_import_studio = True
		try:
			rejected.refuse_if_rejected("PC-00163")
		finally:
			frappe.flags.in_import_studio = False


class TestHidden(RejectedCase):
	def test_board_list_week_ready_hide_it_and_count_it(self):
		self.reject()
		board = self.call(pieces.board)
		assert_matches_shape(board, "pieces.board")
		self.assertEqual(board["rejected_count"], 1)
		ids = {i["id"] for c in board["columns"] for i in c["items"]}
		self.assertNotIn("PC-00163", ids)
		self.assertEqual([c["stage"] for c in board["columns"]].count("Rejected"), 0)
		listed = self.call(pieces.list, limit=50)
		assert_matches_shape(listed, "pieces.list")
		self.assertNotIn("PC-00163", {p["id"] for p in listed["items"]})
		self.assertEqual(listed["rejected_count"], 1)
		only = self.call(pieces.list, stage="Rejected")
		self.assertEqual([p["id"] for p in only["items"]], ["PC-00163"])
		self.assertEqual(only["rejected_count"], 0)
		searched = self.call(pieces.list, q="Thank you")
		self.assertEqual(searched["items"], [])
		ready = self.call(pieces.ready)
		self.assertNotIn("PC-00163", {p["id"] for p in ready["waiting"]["items"]})

	def test_this_week_and_calendar_and_today_leave_it_out(self):
		self.site.row("Studio Piece", "PC-00163")["due_date"] = datetime(2026, 11, 26).date()
		self.assertIn("PC-00163", str(self.call(pieces.this_week, week_start="2026-11-21")))
		self.reject()
		week = self.call(pieces.this_week, week_start="2026-11-21")
		self.assertNotIn("PC-00163", str(week))
		cal = self.call(calendar.range_, from_="2026-11-27", to="2026-12-03") if hasattr(calendar, "range_") else None
		if cal is not None:
			self.assertNotIn("SP-2026-00218", str(cal["posts"]))


class TestModes(RejectedCase):
	def test_organic_hides_paid_only_and_paid_keeps_creatives_used_for_paid(self):
		self.site.row("Studio Piece", "PC-00163")["use"] = "Paid only"
		self.site.row("Studio Piece", "PC-00163")["stage"] = "Approved"  # Paid only stays visible in Organic at To edit and In review
		self.site.row("Studio Piece", "PC-00188")["use"] = "Feed + paid"
		organic = {p["id"] for p in self.call(pieces.list, mode="organic", limit=50)["items"]}
		self.assertNotIn("PC-00163", organic)
		self.assertIn("PC-00188", organic)
		paid = {p["id"] for p in self.call(pieces.list, mode="paid", limit=50)["items"]}
		self.assertEqual(paid, {"PC-00163", "PC-00188"})  # stories and tasks never
		board = self.call(pieces.board, mode="paid")
		self.assertEqual({i["id"] for c in board["columns"] for i in c["items"]}, {"PC-00163", "PC-00188"})
		self.refused("VALIDATION", pieces.list, mode="nonsense")

	def test_organic_still_shows_a_paid_only_piece_in_to_edit_and_in_review_and_finds_it_by_id(self):
		row = self.site.row("Studio Piece", "PC-00163")
		row["use"] = "Paid only"
		for stage, shown in (("To edit", True), ("In review", True), ("Approved", False), ("Script", False)):
			row["stage"] = stage
			organic = {p["id"] for p in self.call(pieces.list, mode="organic", limit=50)["items"]}
			self.assertEqual("PC-00163" in organic, shown, stage)
			board = self.call(pieces.board, mode="organic")
			self.assertEqual("PC-00163" in {i["id"] for c in board["columns"] for i in c["items"]}, shown, stage)
		row["stage"] = "In review"
		self.assertEqual([p["id"] for p in self.call(pieces.list, mode="organic", q="00163")["items"]], ["PC-00163"])
		self.assertEqual([p["id"] for p in self.call(pieces.list, q="PC-00163")["items"]], ["PC-00163"])
