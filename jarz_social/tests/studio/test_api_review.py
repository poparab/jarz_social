"""The review endpoints (API_CONTRACT 3.3, 3.5, 3.6) against an in-memory site:

versions.approve / fix / clear_review / ratings / set_meta, pieces.move / history, inbox.to_approve (and counts),
and the agreement between the ``actions`` an object offers and what the matching endpoint accepts.
"""

from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import inbox, pieces, versions
from jarz_social.services.studio import gate, inbox_api, lifecycle, lifecycle_facts
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

V188 = "PC-00188-v1"
P188 = "PC-00188"
POST188 = "SP-2026-00224"
OLD = "2026-11-20T10:00:00+02:00"


class ReviewCase(unittest.TestCase):
	"""The content world with PC-00188 (a reel In review) ready to approve: its gate passes (an imported piece
	skips only the attestations), its post is Checked."""

	def setUp(self):
		self.w = World(self)
		self.site = s = self.w.site
		old_flags = getattr(frappe, "flags", None)
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", old_flags))
		self.notices: list = []
		for target, name, repl in (
			(lifecycle_facts, "users_with_role", lambda role: ["abdelrahman@jarz.test"]),
			(lifecycle_facts, "owner_users", lambda piece: ["kareem@jarz.test"]),
			(lifecycle.notify, "notify", lambda *a, **k: self.notices.append(a) or []),
		):
			p = mock.patch.object(target, name, repl)
			p.start()
			self.addCleanup(p.stop)
		s.row("Studio Piece", P188)["legacy_gate_waived"] = 1
		s.row("Social Post", POST188).update(status="Checked", workflow_state="Checked", preflight_ok=1, content_hash="h1")
		name_version = s.validators["Studio Version"]

		def version_controller(doc):  # the naming plus the review stamp the real controller makes
			name_version(doc)
			before = s.row("Studio Version", doc.name) if doc.name else None
			if before is not None and (before.get("review_outcome") or "") != (doc.review_outcome or ""):
				doc.reviewed_by = s.user if doc.review_outcome else None
				doc.reviewed_at = s.clock if doc.review_outcome else None

		def post_controller(doc):
			doc.status = doc.workflow_state
			if doc.workflow_state == "Scheduled" and doc.flags.studio_approved_by:
				doc.approved_by = doc.flags.studio_approved_by
				doc.approval_hash = doc.content_hash

		s.validators["Studio Version"] = version_controller
		s.validators["Social Post"] = post_controller
		self.n = 0
		self.login("abdelrahman")

	# ---- helpers ---------------------------------------------------------------------------
	def login(self, who, mode="Live"):
		self.site.login(USERS[who], ROLES[who], mode)

	def rid(self):
		self.n += 1
		return f"rv-{self.n}"

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)
		return self.site.error["error"]

	def version(self, name=V188):
		return self.site.row("Studio Version", name)

	def piece(self, name=P188):
		return self.site.row("Studio Piece", name)

	def post(self, name=POST188):
		return self.site.row("Social Post", name)

	def publish(self):
		self.site.add("Social Post", name="SP-PUB", studio_piece=P188, studio_version=V188, studio_channel="Feed reel",
			status="Published", slot_time=datetime(2026, 11, 20), modified=datetime(2026, 11, 20))  # fmt: skip

	def snapshot(self):
		return copy.deepcopy(self.site.tables)

	def restore(self, snap):
		self.site.tables = copy.deepcopy(snap)
		self.site.cache.store.clear()
		self.site.response.clear()

	def approved(self):
		out = self.call(versions.approve, version_id=V188, request_id=self.rid())
		self.assertIsNotNone(out, self.site.error)
		return out


# ===================================================================== versions.approve


class TestApprove(ReviewCase):
	def test_approve_returns_the_version_stamps_the_post_and_schedules_the_piece(self):
		out = self.call(versions.approve, version_id=V188, request_id=self.rid())
		assert_matches_shape(out, "versions.approve")
		self.assertEqual((out["review_outcome"], out["awaiting_review"]), ("Approved", False))
		self.assertEqual(out["reviewed_by"]["key"], "abdelrahman")
		self.assertEqual(out["piece"]["stage"], "Scheduled")
		self.assertEqual(out["actions"][:2], ["fix", "clear_review"])  # Approved: nothing left to approve
		post = self.post()
		self.assertEqual((post["status"], post["approved_by"], post["approval_hash"]), ("Scheduled", USERS["abdelrahman"], "h1"))
		self.assertEqual(self.piece()["stage"], "Scheduled")

	def test_only_the_founder_may_approve(self):
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", versions.approve, version_id=V188, request_id=self.rid())
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", versions.approve, version_id=V188, request_id=self.rid())
		self.site.login("robot@jarz.test", ["Studio Uploader"])
		self.refused("NOT_PERMITTED", versions.approve, version_id=V188, request_id=self.rid())
		self.assertFalse(self.version().get("review_outcome"))

	def test_shadow_mode_refuses(self):
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", versions.approve, version_id=V188, request_id=self.rid())
		self.assertFalse(self.version().get("review_outcome"))

	def test_replay_returns_the_first_result_and_changes_nothing(self):
		first = self.call(versions.approve, version_id=V188, request_id="same")
		self.assertEqual(self.call(versions.approve, version_id=V188, request_id="same"), first)
		self.assertEqual(self.site.count("Social Post", {"status": "Scheduled"}), 1)
		self.assertEqual(self.refused("VALIDATION", versions.approve, version_id="PC-00163-v2", request_id="same")["field"], "request_id")

	def test_approving_an_approved_version_is_already_done_with_the_version(self):
		self.approved()
		err = self.refused("ALREADY_DONE", versions.approve, version_id=V188, request_id=self.rid())
		assert_matches_shape(err["current"], "Version")
		self.assertEqual(err["current"]["review_outcome"], "Approved")

	def test_the_gate_runs_again_and_a_refusal_lists_the_problems(self):
		self.piece()["legacy_gate_waived"] = 0
		err = self.refused("GATE_FAILED", versions.approve, version_id=V188, request_id=self.rid())
		self.assertIn("gate_read", [p["code"] for p in err["problems"]])
		self.assertFalse(self.version().get("review_outcome"))
		self.assertEqual(self.post()["status"], "Checked")

	def test_not_found_stale_and_published(self):
		self.refused("NOT_FOUND", versions.approve, version_id="PC-99999-v1", request_id=self.rid())
		err = self.refused("STALE", versions.approve, version_id=V188, base_modified=OLD, request_id=self.rid())
		assert_matches_shape(err["current"], "Version")
		self.assertFalse(self.version().get("review_outcome"))
		self.publish()
		err = self.refused("ALREADY_DONE", versions.approve, version_id=V188, request_id=self.rid())
		assert_matches_shape(err["current"], "Version")

	def test_a_version_the_founder_sent_back_can_be_approved_instead(self):
		self.call(versions.fix, version_id=V188, reason="Recut the opening", request_id=self.rid())
		self.piece()["legacy_gate_waived"] = 1  # the send-back ended the waiver: the full gate applies again
		out = self.call(versions.approve, version_id=V188, request_id=self.rid())
		assert_matches_shape(out, "versions.approve")
		self.assertEqual((out["review_outcome"], out["review_reason"]), ("Approved", None))

	def test_an_old_version_cannot_be_approved(self):
		err = self.refused("GATE_FAILED", versions.approve, version_id="PC-00163-v1", request_id=self.rid())
		self.assertIn("not_current", [p["code"] for p in err["problems"]])


# ===================================================================== versions.fix


class TestFix(ReviewCase):
	def test_fix_sends_the_piece_back_with_the_reason_and_tells_the_owner(self):
		out = self.call(versions.fix, version_id=V188, reason="Recut the opening", request_id=self.rid())
		assert_matches_shape(out, "versions.fix")
		self.assertEqual((out["review_outcome"], out["review_reason"]), ("Fix", "Recut the opening"))
		self.assertEqual(out["piece"]["stage"], "To edit")
		self.assertEqual(self.piece()["stage"], "To edit")
		self.assertIn("Sent back: Recut the opening", self.piece()["note"])
		self.assertEqual([n[0] for n in self.notices if n[0] == "sent_back"], ["sent_back"])  # told once, by the service

	def test_fix_after_approve_withdraws_the_unpublished_posts(self):
		self.approved()
		self.assertEqual(self.post()["status"], "Scheduled")
		out = self.call(versions.fix, version_id=V188, reason="Wrong price", request_id=self.rid())
		assert_matches_shape(out, "versions.fix")
		post = self.post()
		self.assertEqual((post["status"], post["approval_hash"], post["approved_by"]), ("Draft", None, None))
		self.assertEqual(self.piece()["stage"], "To edit")

	def test_a_reason_is_needed(self):
		for reason in (None, "", "   "):
			err = self.refused("VALIDATION", versions.fix, version_id=V188, reason=reason, request_id=self.rid())
			self.assertEqual(err["field"], "reason")
		self.assertFalse(self.version().get("review_outcome"))

	def test_roles_and_shadow(self):
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", versions.fix, version_id=V188, reason="x", request_id=self.rid())
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", versions.fix, version_id=V188, reason="x", request_id=self.rid())

	def test_replay_and_the_same_reason_again_is_already_done(self):
		first = self.call(versions.fix, version_id=V188, reason="Recut", request_id="fx")
		self.assertEqual(self.call(versions.fix, version_id=V188, reason="Recut", request_id="fx"), first)
		err = self.refused("ALREADY_DONE", versions.fix, version_id=V188, reason="Recut", request_id=self.rid())
		assert_matches_shape(err["current"], "Version")
		self.assertEqual(err["current"]["review_outcome"], "Fix")

	def test_not_found_stale_published_and_not_current(self):
		self.refused("NOT_FOUND", versions.fix, version_id="PC-99999-v1", reason="x", request_id=self.rid())
		err = self.refused("STALE", versions.fix, version_id=V188, reason="x", base_modified=OLD, request_id=self.rid())
		assert_matches_shape(err["current"], "Version")
		err = self.refused("GATE_FAILED", versions.fix, version_id="PC-00163-v1", reason="x", request_id=self.rid())
		self.assertEqual([p["code"] for p in err["problems"]], ["not_current"])
		self.publish()
		self.refused("ALREADY_DONE", versions.fix, version_id=V188, reason="x", request_id=self.rid())
		self.assertFalse(self.version().get("review_outcome"))


# ===================================================================== versions.clear_review


class TestClearReview(ReviewCase):
	def test_clear_after_approve_withdraws_the_posts_and_puts_the_piece_back_in_review(self):
		self.approved()
		out = self.call(versions.clear_review, version_id=V188, request_id=self.rid())
		assert_matches_shape(out, "versions.clear_review")
		self.assertEqual((out["review_outcome"], out["awaiting_review"], out["piece"]["stage"]), (None, True, "In review"))
		self.assertEqual(self.post()["status"], "Draft")
		self.assertEqual(out["actions"][:2], ["approve", "fix"])

	def test_clear_after_fix_puts_the_piece_back_in_review(self):
		self.call(versions.fix, version_id=V188, reason="Recut", request_id=self.rid())
		out = self.call(versions.clear_review, version_id=V188, request_id=self.rid())
		assert_matches_shape(out, "versions.clear_review")
		self.assertEqual((out["review_reason"], out["piece"]["stage"]), (None, "In review"))
		self.assertEqual(self.piece()["stage"], "In review")

	def test_nothing_to_clear_is_already_done(self):
		err = self.refused("ALREADY_DONE", versions.clear_review, version_id=V188, request_id=self.rid())
		assert_matches_shape(err["current"], "Version")

	def test_roles_shadow_replay_stale_published_and_not_found(self):
		self.approved()
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", versions.clear_review, version_id=V188, request_id=self.rid())
		self.login("abdelrahman", "Shadow")
		self.refused("SHADOW_MODE", versions.clear_review, version_id=V188, request_id=self.rid())
		self.login("abdelrahman")
		self.refused("NOT_FOUND", versions.clear_review, version_id="PC-99999-v1", request_id=self.rid())
		self.refused("STALE", versions.clear_review, version_id=V188, base_modified=OLD, request_id=self.rid())
		self.refused("GATE_FAILED", versions.clear_review, version_id="PC-00163-v1", request_id=self.rid())
		first = self.call(versions.clear_review, version_id=V188, request_id="cl")
		self.assertEqual(self.call(versions.clear_review, version_id=V188, request_id="cl"), first)
		self.approved()
		self.publish()
		self.refused("ALREADY_DONE", versions.clear_review, version_id=V188, request_id=self.rid())
		self.assertEqual(self.version()["review_outcome"], "Approved")


# ===================================================================== versions.ratings / set_meta


class TestRatings(ReviewCase):
	def test_everyones_ratings_with_who_is_still_to_rate(self):
		out = self.call(versions.ratings, version_id="PC-00163-v2")
		assert_matches_shape(out, "versions.ratings")
		self.assertEqual((out["stats"]["n"], out["stats"]["avg"]), (2, 4.5))
		self.assertEqual(out["stats"]["waiting"], [{"key": "kareem", "full_name": "Kareem"}])
		self.assertEqual([(r["person"]["key"], r["score"]) for r in out["items"]], [("ali", 5), ("abdelrahman", 4)])  # newest first
		self.assertEqual(out["items"][1]["comment"], "Strong")

	def test_an_unrated_version_and_the_roles(self):
		out = self.call(versions.ratings, version_id=V188)
		assert_matches_shape(out, "versions.ratings")
		self.assertEqual((out["stats"]["n"], out["items"]), (0, []))
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.assertIsNotNone(self.call(versions.ratings, version_id=V188))
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(versions.ratings, version_id=V188))  # v1.1: the script user reads
		self.login("abdelrahman")
		self.refused("NOT_FOUND", versions.ratings, version_id="PC-99999-v1")


class TestSetMeta(ReviewCase):
	def meta(self, fields, **kw):
		return self.call(versions.set_meta, version_id="PC-00163-v2", fields=fields, **kw)

	def test_the_lead_changes_a_locked_versions_meta_fields(self):
		self.login("ali")
		out = self.meta({"rating_open": False, "ad_route": "ad only", "theme": "Gifting", "tags": ["Batch A", " "], "team_note": "Hold for Eid", "rate_prompt": "Is it clear?"})
		assert_matches_shape(out, "versions.set_meta")
		self.assertEqual(
			(out["rating_open"], out["ad_route"], out["theme"], out["tags"], out["team_note"], out["rate_prompt"]),
			(False, "ad only", "Gifting", ["Batch A"], "Hold for Eid", "Is it clear?"),
		)
		self.assertTrue(out["locked"])

	def test_a_json_string_a_null_clears_and_hiding_never_changes_the_current_version(self):
		out = self.meta('{"theme": null, "hidden": true}')
		assert_matches_shape(out, "versions.set_meta")
		self.assertEqual((out["theme"], out["hidden"]), (None, True))
		self.assertEqual(self.version("PC-00163-v2")["is_current"], 1)  # hidden means "not in the rating feed" only; the last version still goes out

	def test_validation(self):
		for fields in (None, {}, {"review_outcome": "Approved"}, {"ad_route": "everywhere"}, {"hidden": "yes"}, {"tags": "a"}, {"theme": 4}, {"team_note": "x" * 2001}):
			err = self.refused("VALIDATION", versions.set_meta, version_id="PC-00163-v2", fields=fields)
			self.assertEqual(err["field"], "fields", fields)

	def test_roles_shadow_stale_and_not_found(self):
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", versions.set_meta, version_id="PC-00163-v2", fields={"theme": "x"})
		self.login("ali", "Shadow")
		self.refused("SHADOW_MODE", versions.set_meta, version_id="PC-00163-v2", fields={"theme": "x"})
		self.login("ali")
		err = self.refused("STALE", versions.set_meta, version_id="PC-00163-v2", fields={"theme": "x"}, base_modified=OLD)
		assert_matches_shape(err["current"], "Version")
		self.refused("NOT_FOUND", versions.set_meta, version_id="PC-99999-v1", fields={"theme": "x"})
		self.assertIsNone(self.site.row("Studio Version", "PC-00163-v2").get("theme"))


# ===================================================================== pieces.move / pieces.history


class TestMove(ReviewCase):
	def move(self, piece_id="PC-00163", to="Script", **kw):
		kw.setdefault("request_id", self.rid())
		return self.call(pieces.move, piece_id=piece_id, to=to, **kw)

	def test_a_move_back_takes_a_reason_and_records_it(self):
		out = self.move(reason="The script needs a rewrite")
		assert_matches_shape(out, "pieces.move")
		self.assertEqual(out["stage"], "Script")
		self.assertIn("Moved back to Script: The script needs a rewrite", self.piece("PC-00163")["note"])

	def test_a_move_back_without_a_reason_is_a_validation_error_and_changes_nothing(self):
		for reason in (None, "", "  "):
			err = self.refused("VALIDATION", pieces.move, piece_id="PC-00163", to="Script", reason=reason, request_id=self.rid())
			self.assertEqual(err["field"], "reason")
		self.assertEqual(self.piece("PC-00163")["stage"], "In review")

	def test_the_service_enforces_the_same_rule(self):
		with self.assertRaises(StudioValidationError) as cm:
			lifecycle.move("PC-00163", "Idea", {"roles": ["Studio Marketing Lead"], "person": "ali"}, " ")
		self.assertEqual(cm.exception.field, "reason")
		with self.assertRaises(StudioValidationError):
			lifecycle.move("PC-00163", "Idea", {"roles": ["Studio Marketing Lead"], "person": "ali"})
		self.assertEqual(lifecycle.move_needs("In review", "Script"), "reason")
		self.assertEqual(lifecycle.move_needs("Script", "To edit"), "skip_shoot_reason")
		self.assertEqual(lifecycle.move_needs("Idea", "Script"), "")
		self.assertEqual(lifecycle.move_needs("Idea", "Script", reason_required=True), "reason")

	def test_a_forward_move_runs_the_gate(self):
		self.login("ali")
		err = self.refused("GATE_FAILED", pieces.move, piece_id="PC-00001", to="Script", request_id=self.rid())
		self.assertIn("script_missing", [p["code"] for p in err["problems"]])
		self.assertEqual(self.piece("PC-00001")["stage"], "Idea")
		with mock.patch.object(gate, "gate_problems", return_value=[]):  # the gate has its own tests (test_gate.py)
			out = self.move("PC-00001", "Script")
		assert_matches_shape(out, "pieces.move")
		self.assertEqual(out["stage"], "Script")
		self.assertFalse(self.piece("PC-00001").get("note"))  # a forward move adds no reason line

	def test_a_move_the_system_makes_is_refused_with_comes_by_itself(self):
		err = self.refused("GATE_FAILED", pieces.move, piece_id="PC-00163", to="Approved", request_id=self.rid())
		self.assertEqual([p["code"] for p in err["problems"]], ["comes_by_itself"])
		self.refused("VALIDATION", pieces.move, piece_id="PC-00163", to="Nowhere", request_id=self.rid())
		self.refused("VALIDATION", pieces.move, piece_id="PC-00163", to=None, request_id=self.rid())

	def test_the_same_stage_is_already_done_with_the_piece(self):
		err = self.refused("ALREADY_DONE", pieces.move, piece_id="PC-00163", to="In review", request_id=self.rid())
		assert_matches_shape(err["current"], "Piece")

	def test_roles_shadow_stale_not_found_and_replay(self):
		self.login("kareem")  # a creator who owns the piece may move it within what the lifecycle allows
		self.refused("NOT_PERMITTED", pieces.move, piece_id="PC-00163", to="Script", reason="x", request_id=self.rid())  # back moves are the lead's
		for who in ("reem",):
			self.login(who)
			self.refused("NOT_PERMITTED", pieces.move, piece_id="PC-00163", to="Script", reason="x", request_id=self.rid())
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", pieces.move, piece_id="PC-00163", to="Script", reason="x", request_id=self.rid())
		self.login("ali", "Shadow")
		self.refused("SHADOW_MODE", pieces.move, piece_id="PC-00163", to="Script", reason="x", request_id=self.rid())
		self.login("ali")
		self.refused("NOT_FOUND", pieces.move, piece_id="PC-99999", to="Script", reason="x", request_id=self.rid())
		err = self.refused("STALE", pieces.move, piece_id="PC-00163", to="Script", reason="x", base_modified=OLD, request_id=self.rid())
		assert_matches_shape(err["current"], "Piece")
		first = self.move(reason="Rewrite", request_id="mv")
		self.assertEqual(self.move(reason="Rewrite", request_id="mv"), first)
		self.assertEqual(self.piece("PC-00163")["note"].count("Moved back to Script"), 1)

	def test_a_parked_piece_does_not_move(self):
		err = self.refused("GATE_FAILED", pieces.move, piece_id="PC-00002", to="Idea", reason="x", request_id=self.rid())
		self.assertEqual([p["code"] for p in err["problems"]], ["parked"])

	def test_back_moves_carry_the_reason_need_in_next_moves(self):
		out = self.call(pieces.get, piece_id="PC-00163")
		self.assertEqual({m["to"]: m["needs"] for m in out["next_moves"]}, {"Idea": "reason", "Script": "reason", "To shoot": "reason"})

	def test_the_story_lead_and_the_bot_are_not_offered_the_move(self):
		self.login("reem")
		out = self.call(pieces.get, piece_id="PC-00001")
		self.assertNotIn("move", out["actions"])
		self.assertEqual(out["next_moves"], [])


class TestHistory(ReviewCase):
	def seed_history(self):
		def change(at, who, field, old, new):
			self.site.add("Version", ref_doctype="Studio Piece", docname="PC-00163", owner=USERS[who], creation=at,
				data=json.dumps({"changed": [[field, old, new]]}))  # fmt: skip

		change(datetime(2026, 11, 15, 1, 46), "ali", "stage", "Script", "To edit")
		change(datetime(2026, 11, 23, 16, 12), "ali", "stage", "To edit", "In review")
		change(datetime(2026, 11, 21, 9), "kareem", "due_date", None, "2026-11-30")

	def test_newest_first_with_the_founders_review_and_the_shape(self):
		self.seed_history()
		out = self.call(pieces.history, piece_id="PC-00163")
		assert_matches_shape(out, "pieces.history")
		self.assertEqual(
			[(i["field"], i["at"][:10]) for i in out["items"]],
			[("stage", "2026-11-23"), ("version", "2026-11-22"), ("due_date", "2026-11-21"), ("stage", "2026-11-15")],
		)
		self.assertEqual(out["items"][0]["summary"], "Moved from To edit to In review")
		self.assertEqual(out["items"][1]["summary"], "Abdelrahman sent v1 back: Move the headline")
		self.assertIsNone(out["next"])

	def test_paging_never_repeats_or_skips(self):
		self.seed_history()
		seen, after = [], None
		for _ in range(6):
			page = self.call(pieces.history, piece_id="PC-00163", limit=1, after=after)
			assert_matches_shape(page, "pieces.history")
			seen += [(i["at"], i["field"], i["new"]) for i in page["items"]]
			after = page["next"]
			if not after:
				break
		full = self.call(pieces.history, piece_id="PC-00163")
		self.assertEqual(seen, [(i["at"], i["field"], i["new"]) for i in full["items"]])
		self.assertEqual(len(seen), 4)
		self.refused("VALIDATION", pieces.history, piece_id="PC-00163", after="not-a-cursor")
		self.refused("VALIDATION", pieces.history, piece_id="PC-00163", limit=0)

	def test_the_piece_page_shows_the_same_history(self):
		self.seed_history()
		piece = self.call(pieces.get, piece_id="PC-00163")
		self.assertEqual(piece["history"], self.call(pieces.history, piece_id="PC-00163")["items"])
		self.assertEqual(piece["history_total"], 4)

	def test_roles_and_not_found(self):
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.assertIsNotNone(self.call(pieces.history, piece_id="PC-00163"))
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(pieces.history, piece_id="PC-00163"))
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.refused("NOT_PERMITTED", pieces.history, piece_id="PC-00163")
		self.login("ali")
		self.refused("NOT_FOUND", pieces.history, piece_id="PC-99999")
		self.assertEqual(self.call(pieces.history, piece_id="PC-00001"), {"items": [], "next": None})


# ===================================================================== inbox.to_approve


class TestToApprove(ReviewCase):
	def seed_waits(self):
		self.site.add("Version", ref_doctype="Studio Piece", docname="PC-00163", owner=USERS["ali"], creation=datetime(2026, 11, 23, 16, 12),
			data=json.dumps({"changed": [["stage", "To edit", "In review"]]}))  # fmt: skip
		self.site.add("Version", ref_doctype="Studio Piece", docname=P188, owner=USERS["ali"], creation=datetime(2026, 11, 24, 9, 30),
			data=json.dumps({"changed": [["stage", "To edit", "In review"]]}))  # fmt: skip

	def test_oldest_wait_first_with_everything_on_the_card(self):
		self.seed_waits()
		out = self.call(inbox.to_approve)
		assert_matches_shape(out, "inbox.to_approve")
		self.assertEqual([c["version"]["id"] for c in out["items"]], ["PC-00163-v2", V188])
		first = out["items"][0]
		self.assertEqual((first["position"], first["total"], first["waiting_since"]), (1, 2, "2026-11-23T16:12:00+02:00"))
		self.assertEqual(first["piece"]["id"], "PC-00163")
		self.assertEqual([p["id"] for p in first["posts"]], ["SP-2026-00218"])
		self.assertTrue(first["caption"].endswith("#JarzEgypt"))
		self.assertEqual(first["gate"]["version_id"], "PC-00163-v2")
		self.assertEqual((out["items"][1]["position"], out["items"][1]["posts"][0]["id"]), (2, POST188))

	def test_a_wait_without_a_recorded_move_falls_back_to_when_the_version_was_made(self):
		out = self.call(inbox.to_approve)
		self.assertEqual(out["items"][0]["waiting_since"], "2026-11-22T13:10:00+02:00")
		self.assertEqual(out["items"][1]["waiting_since"], "2026-11-22T13:10:00+02:00")  # a tie: ordered by version id
		self.assertEqual([c["version"]["id"] for c in out["items"]], ["PC-00163-v2", V188])

	def test_cursor_paging(self):
		self.seed_waits()
		one = self.call(inbox.to_approve, limit=1)
		assert_matches_shape(one, "inbox.to_approve")
		self.assertEqual(([c["version"]["id"] for c in one["items"]], bool(one["next"])), (["PC-00163-v2"], True))
		two = self.call(inbox.to_approve, limit=1, after=one["next"])
		self.assertEqual(([c["version"]["id"] for c in two["items"]], two["next"]), ([V188], None))
		self.assertEqual((two["items"][0]["position"], two["items"][0]["total"]), (2, 2))
		self.refused("VALIDATION", inbox.to_approve, after="nope")

	def test_a_decided_version_leaves_the_list_and_the_count_together(self):
		self.seed_waits()
		self.assertEqual(self.call(inbox.counts)["to_approve"], 2)
		self.approved()
		out = self.call(inbox.to_approve)
		self.assertEqual([c["version"]["id"] for c in out["items"]], ["PC-00163-v2"])
		self.assertEqual(out["items"][0]["total"], 1)
		self.assertEqual(self.call(inbox.counts)["to_approve"], 1)
		self.call(versions.clear_review, version_id=V188, request_id=self.rid())
		self.assertEqual(self.call(inbox.counts)["to_approve"], len(self.call(inbox.to_approve)["items"]), 2)

	def test_counts_and_the_list_use_one_query(self):
		for stage in ("In review", "To edit", "Script"):
			self.piece()["stage"] = stage
			self.assertEqual(self.call(inbox.counts)["to_approve"], len(self.call(inbox.to_approve)["items"]))
		self.version("PC-00163-v2")["review_outcome"] = "Fix"
		self.assertEqual(self.call(inbox.counts)["to_approve"], len(self.call(inbox.to_approve)["items"]))
		self.piece("PC-00163")["archived"] = 1
		self.assertEqual(self.call(inbox.counts)["to_approve"], len(self.call(inbox.to_approve)["items"]))

	def test_founder_only(self):
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", inbox.to_approve)
		self.login("ali")
		self.assertEqual(self.call(inbox.counts)["to_approve"], 0)  # the lead sees zero; the founder sees the cards
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", inbox.to_approve)

	def test_nothing_waiting(self):
		for p in ("PC-00163", P188):
			self.piece(p)["stage"] = "To edit"
		self.assertEqual(self.call(inbox.to_approve), {"items": [], "next": None})
		self.assertEqual(self.call(inbox.counts)["to_approve"], 0)


class TestApprovalsClear(ReviewCase):
	"""The founder's approvals list: the hard-yes and trial flags, and the ``approved`` scope."""

	NOW = datetime(2026, 11, 27, 9, 0)  # POST188 goes out the same evening, 20:00

	def pin_now(self):
		p = mock.patch.object(inbox_api, "_now", lambda: self.NOW)
		p.start()
		self.addCleanup(p.stop)

	def card(self, out, version=V188):
		return next(c for c in out["items"] if c["version"]["id"] == version)

	def trial_post(self, status="Published"):
		self.site.add("Social Post", name="SP-TRIAL", studio_piece=P188, studio_version=V188, studio_channel="Trial reel",
			status=status, slot_time=datetime(2026, 11, 20), modified=datetime(2026, 11, 20))  # fmt: skip

	def test_a_plain_card_needs_no_hard_yes_and_did_not_run_as_a_trial(self):
		c = self.card(self.call(inbox.to_approve))
		self.assertEqual((c["needs_hard_yes"], c["hard_yes_reason"], c["ran_as_trial"]), (False, None, False))

	def test_a_price_or_a_box_in_the_caption_needs_the_hard_yes(self):
		for words in ("Jarz Gathering Box, 4 جار", "الأوردر بـ 480 EGP بس", "عروض البوكس", "Jarz Sweet Six"):
			self.post()["caption"] = words + " #JarzEgypt"
			c = self.card(self.call(inbox.to_approve))
			self.assertEqual((c["needs_hard_yes"], c["hard_yes_reason"]), (True, "price_or_box"), words)
			assert_matches_shape(c, "ApproveCard")

	def test_a_paid_only_piece_with_no_post_is_in_the_queue_under_its_own_group(self):
		self.piece()["use"] = "Paid only"
		self.piece()["ad_copy"] = self.post()["caption"]
		self.site.row("Social Post", POST188)["status"] = "Cancelled"  # no live organic post
		c = self.card(self.call(inbox.to_approve))
		self.assertEqual((c["for_ads"], c["group_label"], c["posts"]), (True, "For ads (no date)", []))
		self.assertEqual(self.call(inbox.counts)["to_approve"], len(self.call(inbox.to_approve)["items"]))  # badge and list agree
		assert_matches_shape(c, "ApproveCard")
		out = self.call(versions.approve, version_id=V188, request_id=self.rid())
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(out["piece"]["stage"], "Approved")  # no dated post, so it waits as Approved for paid

	def test_a_feed_card_is_not_for_ads(self):
		c = self.card(self.call(inbox.to_approve))
		self.assertEqual((c["for_ads"], c["group_label"]), (False, None))

	def test_a_launch_piece_needs_the_hard_yes(self):
		self.piece()["launch"] = "MOM-0001"
		c = self.card(self.call(inbox.to_approve))
		self.assertEqual((c["needs_hard_yes"], c["hard_yes_reason"]), (True, "launch"))

	def test_a_piece_that_already_ran_as_a_trial_says_so(self):
		self.trial_post()
		self.assertTrue(self.card(self.call(inbox.to_approve))["ran_as_trial"])
		self.site.row("Social Post", "SP-TRIAL")["status"] = "Scheduled"  # a trial still to go out is not a run
		self.assertFalse(self.card(self.call(inbox.to_approve))["ran_as_trial"])

	def test_the_trial_post_itself_is_not_flagged(self):
		self.trial_post()
		self.post()["studio_channel"] = "Trial reel"
		self.assertFalse(self.card(self.call(inbox.to_approve))["ran_as_trial"])

	def test_the_verdict_line_is_on_the_card(self):
		c = self.card(self.call(inbox.to_approve), "PC-00163-v2")
		self.assertTrue(c["version"]["verdict"]["why"])

	def test_scope_must_be_waiting_or_approved(self):
		self.refused("VALIDATION", inbox.to_approve, scope="everything")

	def test_the_approved_scope_lists_what_goes_out_in_the_next_7_days(self):
		self.pin_now()
		self.assertEqual(self.call(inbox.to_approve, scope="approved"), {"items": [], "next": None})
		self.approved()
		out = self.call(inbox.to_approve, scope="approved")
		assert_matches_shape(out, "inbox.to_approve")
		self.assertEqual([c["version"]["id"] for c in out["items"]], [V188])
		c = out["items"][0]
		self.assertEqual((c["version"]["review_outcome"], c["posts"][0]["id"]), ("Approved", POST188))
		self.assertIn("clear_review", c["version"]["actions"])
		self.assertTrue(c["waiting_since"])  # when he approved it
		self.assertNotIn(V188, [x["version"]["id"] for x in self.call(inbox.to_approve)["items"]])  # no longer waiting

	def test_the_approved_scope_leaves_out_slots_beyond_7_days_and_long_gone(self):
		self.pin_now()
		self.approved()
		self.post()["slot_time"] = datetime(2026, 12, 5, 20)
		self.assertEqual(self.call(inbox.to_approve, scope="approved")["items"], [])
		self.post()["slot_time"] = datetime(2026, 11, 25, 20)
		self.assertEqual(self.call(inbox.to_approve, scope="approved")["items"], [])
		self.post()["slot_time"] = datetime(2026, 11, 26, 20)  # passed within the last day and still not out: kept
		self.assertEqual(len(self.call(inbox.to_approve, scope="approved")["items"]), 1)

	def test_a_published_post_is_not_going_out(self):
		self.pin_now()
		self.approved()
		self.post()["status"] = "Published"
		self.assertEqual(self.call(inbox.to_approve, scope="approved")["items"], [])

	def test_undoing_the_approval_moves_the_card_back_to_waiting(self):
		self.pin_now()
		self.approved()
		self.call(versions.clear_review, version_id=V188, request_id=self.rid())
		self.assertEqual(self.call(inbox.to_approve, scope="approved")["items"], [])
		self.assertIn(V188, [c["version"]["id"] for c in self.call(inbox.to_approve)["items"]])

	def test_the_approved_scope_is_ordered_by_slot_and_pages(self):
		self.pin_now()
		self.approved()
		self.version("PC-00163-v2")["review_outcome"] = "Approved"  # as if approved the same way
		self.piece("PC-00163")["stage"] = "Scheduled"
		self.site.row("Social Post", "SP-2026-00218")["slot_time"] = datetime(2026, 11, 29, 13)
		out = self.call(inbox.to_approve, scope="approved")
		self.assertEqual([c["version"]["id"] for c in out["items"]], [V188, "PC-00163-v2"])
		one = self.call(inbox.to_approve, scope="approved", limit=1)
		self.assertEqual(([c["version"]["id"] for c in one["items"]], bool(one["next"])), ([V188], True))
		two = self.call(inbox.to_approve, scope="approved", limit=1, after=one["next"])
		self.assertEqual(([c["version"]["id"] for c in two["items"]], two["next"]), (["PC-00163-v2"], None))

	def test_the_approved_scope_is_founder_only(self):
		self.login("ali")
		self.refused("NOT_PERMITTED", inbox.to_approve, scope="approved")


# ===================================================================== actions agree with the endpoints

REFUSALS = ("NOT_PERMITTED", "ALREADY_DONE", "STALE", "VALIDATION")  # what an offered action must never meet


class TestActionsAgree(ReviewCase):
	"""Every action offered on a Version or a Piece for this caller and state is one its endpoint accepts. A
	machine-gate refusal of ``approve`` and a gate refusal of a forward ``move`` are the contract's own answer
	(the buttons show beside ``gate`` and ``next_moves.problems``), so they are allowed; nothing else is."""

	def actions_of(self, version_id=V188):
		return self.call(versions.get, version_id=version_id)["actions"]

	def accepts(self, snap, fn, **kw):
		"""Run ``fn`` on a copy of the world; returns None on success or the error code."""
		out = self.call(fn, request_id=self.rid(), **kw) if "request_id" in fn.__code__.co_varnames else self.call(fn, **kw)
		code = None if out is not None else self.site.error["error"]["code"]
		self.restore(snap)
		return code

	CALLS = {
		"approve": (versions.approve, {}),
		"fix": (versions.fix, {"reason": "Recut"}),
		"clear_review": (versions.clear_review, {}),
	}

	def check_review_state(self, expect):
		"""Founder, version V188 in its current state: the review actions it offers are accepted; the ones it does not
		offer are refused (ALREADY_DONE / GATE_FAILED)."""
		snap = self.snapshot()
		offered = [a for a in self.actions_of() if a in self.CALLS]
		self.assertEqual(offered, expect)
		for name, (fn, extra) in self.CALLS.items():
			code = self.accepts(snap, fn, version_id=V188, **extra)
			if name in offered:  # a machine-gate refusal of approve is the contract's own answer
				self.assertIn(code, (None, "GATE_FAILED") if name == "approve" else (None,), f"{name} is offered but refused with {code}")
			else:
				self.assertIn(code, ("ALREADY_DONE", "GATE_FAILED"), f"{name} is not offered but {code}")

	def test_waiting_version(self):
		self.check_review_state(["approve", "fix"])

	def test_approved_version(self):
		self.approved()
		self.check_review_state(["fix", "clear_review"])

	def test_sent_back_version(self):
		self.call(versions.fix, version_id=V188, reason="Recut the opening", request_id=self.rid())
		self.check_review_state(["approve", "clear_review"])

	def test_published_version_offers_no_review_action(self):
		self.approved()
		self.publish()
		self.check_review_state([])

	def test_an_old_version_offers_no_review_action(self):
		self.assertEqual([a for a in self.actions_of("PC-00163-v1") if a in self.CALLS], [])
		for name, (fn, extra) in self.CALLS.items():
			if name == "clear_review":
				self.assertIn(self.accepts(self.snapshot(), fn, version_id="PC-00163-v1"), ("GATE_FAILED",))
			else:
				self.assertIn(self.accepts(self.snapshot(), fn, version_id="PC-00163-v1", **extra), ("GATE_FAILED",))

	def test_a_gate_that_fails_does_not_hide_the_approve_button_but_the_endpoint_says_why(self):
		self.piece()["legacy_gate_waived"] = 0
		self.assertIn("approve", self.actions_of())
		self.assertEqual(self.accepts(self.snapshot(), versions.approve, version_id=V188), "GATE_FAILED")

	def test_only_the_founder_is_offered_review_actions_and_the_others_are_refused(self):
		snap = self.snapshot()
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.assertEqual([a for a in self.actions_of() if a in self.CALLS], [], who)
			for fn, extra in self.CALLS.values():
				self.assertEqual(self.accepts(snap, fn, version_id=V188, **extra), "NOT_PERMITTED", who)

	def test_rate_comment_and_edit_meta_offered_are_accepted(self):
		snap = self.snapshot()
		calls = {
			"rate": (versions.rate, {"score": 4}),
			"comment": (versions.comment, {"body": "Looks good"}),
			"edit_meta": (versions.set_meta, {"fields": {"theme": "Gifting"}}),
		}
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			self.login(who)
			for vid in (V188, "PC-00163-v2", "PC-00163-v1"):
				offered = self.actions_of(vid)
				for name, (fn, extra) in calls.items():
					code = self.accepts(snap, fn, version_id=vid, **extra)
					if name in offered:
						self.assertIsNone(code, f"{who} {vid} {name}: offered but {code}")
					elif name == "edit_meta":
						self.assertEqual(code, "NOT_PERMITTED", f"{who} {vid}")

	def test_piece_actions_offered_are_accepted(self):
		snap = self.snapshot()
		media = {"static": "MED-000000121", "reel": "MED-000000184"}
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			self.login(who)
			for pid in ("PC-00001", "PC-00002", "PC-00003", "PC-00004", "PC-00163", P188):
				piece = self.call(pieces.get, piece_id=pid)
				self.restore(snap)
				for action in piece["actions"]:
					where = f"{who} {pid} {action}"
					if action == "edit":
						code = self.accepts(snap, pieces.update, piece_id=pid, fields={"note": "A note"})
					elif action == "assign":
						code = self.accepts(snap, pieces.assign, piece_id=pid, assignee="ali")
					elif action == "park":
						code = self.accepts(snap, pieces.park, piece_id=pid, reason="Waiting for the label")
					elif action == "unpark":
						code = self.accepts(snap, pieces.unpark, piece_id=pid)
					elif action == "move":
						for m in piece["next_moves"]:
							if not m["enabled"]:
								continue
							kw = {"reason": "Because"} if m["needs"] in ("reason", "skip_shoot_reason") else {}
							code = self.accepts(snap, pieces.move, piece_id=pid, to=m["to"], **kw)
							self.assertIsNone(code, f"{where} to {m['to']}: offered and enabled but {code}")
						continue
					elif action == "add_version":
						fmt = piece["format"]
						if fmt not in media:
							continue
						code = self.accepts(snap, versions.add, piece_id=pid, kind="video" if fmt == "reel" else fmt, media_ids=[media[fmt]])
					else:
						continue
					self.assertNotIn(code, REFUSALS, f"{where}: offered but {code}")
