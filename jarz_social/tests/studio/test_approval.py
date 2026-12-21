"""Approval (services.studio.approval): approve, fix and clear, their effects on the posts, and publishable."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import approval, gate, lifecycle, lifecycle_facts, versions
from jarz_social.services.studio.errors import (
	StudioAlreadyDoneError,
	StudioGateError,
	StudioNotPermittedError,
	StudioValidationError,
)
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._facts import codes
from jarz_social.tests.studio._stub import FakeSite

FOUNDER = {"roles": ["Studio Founder"], "person": "abdelrahman", "user": "abdo@example.test"}
LEAD = {"roles": ["Studio Marketing Lead"], "person": "ali", "user": "ali@example.test"}

V1 = "PC-00001-v1"


def version_facts(outcome="", **kw):
	return {"name": V1, "is_current": 1, "review_outcome": outcome, "review_reason": kw.get("reason", ""), "n_frames": 0}


class TestApproveProblems(unittest.TestCase):
	def problems(self, stage="In review", outcome="", **over):
		piece = F.piece(stage=stage)
		f = F.facts(piece=piece, version=version_facts(outcome), **over)
		return approval.approve_problems(piece, {"name": V1, "review_outcome": outcome, "is_current": 1}, f)

	def test_in_review_with_a_passing_gate(self):
		self.assertEqual(self.problems(), [])

	def test_only_a_piece_in_review(self):
		self.assertEqual(codes(self.problems(stage="To edit")), ["not_in_review"])
		self.assertEqual(codes(self.problems(stage="Posted")), ["not_in_review"])

	def test_a_newer_unreviewed_version_on_an_approved_piece_can_be_approved(self):
		# PC-00269: the piece stays Approved on its older approved version, the post moved to v2 and waits for v2
		self.assertEqual(self.problems(stage="Approved"), [])
		self.assertEqual(self.problems(stage="Scheduled"), [])
		self.assertEqual(codes(self.problems(stage="Approved", outcome="Fix")), ["not_in_review"])

	def test_changing_his_mind_on_a_version_sent_back(self):
		self.assertEqual(self.problems(stage="To edit", outcome="Fix"), [])

	def test_an_approved_story_is_never_the_founders_to_approve(self):
		# PC-01214 (21 Dec 2026): a loaded story is Approved by the Story Lead's rule and its version never gets a review
		# outcome, so it read as "a newer version waiting" and showed an Approve its gate could never open.
		for stage in ("Approved", "Scheduled"):
			piece = F.piece(stage=stage, format="story", use="Stories only")
			v = {"name": V1, "review_outcome": "", "is_current": 1}
			self.assertEqual(codes(approval.approve_state_problems(piece, v)), ["story_no_review"])
			self.assertEqual(codes(approval.approve_problems(piece, v, F.facts(piece=piece, version=version_facts()))), ["story_no_review"])

	def test_only_the_current_version(self):
		piece = F.piece(stage="In review")
		f = F.facts(piece=piece, version={**version_facts(), "name": "PC-00001-v2"})
		got = approval.approve_problems(piece, {"name": V1, "review_outcome": "", "is_current": 1}, f)
		self.assertIn("not_current", codes(got))

	def test_the_machine_gate_must_still_pass(self):
		self.assertEqual(codes(self.problems(attestations=F.attestations(type=None))), ["gate_type"])
		self.assertIn("waiting_for_judge", codes(self.problems(verdict=None)))  # review is open: no verdict reads as waiting
		self.assertIn("gate_sell", codes(self.problems(verdict={"phase": "final", "verdict": "FIX", "stale": 0})))

	def test_a_waived_piece_skips_only_attestations_and_readings(self):
		piece = F.piece(stage="In review", legacy_gate_waived=1)
		v = {"name": V1, "review_outcome": "", "is_current": 1}
		f = F.facts(piece=piece, version=version_facts(), attestations={}, reading=None)
		self.assertEqual(approval.approve_problems(piece, v, f), [])
		f = F.facts(piece=piece, version=version_facts(), attestations={}, verdict=None)
		self.assertEqual(codes(approval.approve_problems(piece, v, f)), ["waiting_for_judge"])

	def test_parked(self):
		piece = F.piece(stage="In review", parked="x")
		self.assertEqual(codes(approval.approve_problems(piece, {"name": V1}, F.facts(piece=piece))), ["parked"])


class TestFixProblems(unittest.TestCase):
	def test_needs_a_reason_a_review_stage_and_no_publication(self):
		self.assertEqual(approval.fix_problems(F.piece(stage="In review"), "captions", False), [])
		self.assertEqual(codes(approval.fix_problems(F.piece(stage="In review"), " ", False)), ["reason_needed"])
		self.assertEqual(codes(approval.fix_problems(F.piece(stage="To edit"), "x", False)), ["not_in_review"])
		self.assertEqual(codes(approval.fix_problems(F.piece(stage="Approved"), "x", True)), ["locked"])


class TestPublishable(unittest.TestCase):
	def good(self, **post):
		p = F.post(status="Scheduled", studio_piece="PC-00001", studio_version=V1, approval_hash="h1", content_hash="h1", **post)
		f = F.facts(version=version_facts("Approved"))
		f["post_version"] = f["version"]
		return p, f

	def test_passes_when_everything_holds(self):
		p, f = self.good()
		self.assertEqual(approval.publishable(p, f), [])

	def test_a_system_story_needs_no_review_caption_or_verdict(self):
		p = F.post(status="Scheduled", studio_channel="Story", posting_mode="By system", caption="", studio_piece="PC-00001", studio_version=V1)
		f = F.facts(version=version_facts(""))
		f["verdict"] = None
		self.assertEqual(approval.publishable(p, f), [])

	def test_a_system_feed_reel_still_needs_review(self):
		p = F.post(status="Scheduled", studio_channel="Feed reel", posting_mode="By system", studio_piece="PC-00001", studio_version=V1)
		f = F.facts(version=version_facts(""))
		self.assertIn("not_approved", codes(approval.publishable(p, f)))

	def test_a_post_without_studio_links_is_never_affected(self):
		self.assertEqual(approval.publishable({"status": "Scheduled"}, {"studio_live": False}), [])

	def test_shadow_mode(self):
		p, f = self.good()
		f["studio_live"] = False
		self.assertEqual(codes(approval.publishable(p, f)), ["shadow_mode"])

	def test_not_scheduled(self):
		p, f = self.good()
		p["status"] = "Draft"
		self.assertEqual(codes(approval.publishable(p, f)), ["not_scheduled"])

	def test_outcome_not_approved(self):
		for outcome in ("", "Fix"):
			p, f = self.good()
			f["version"] = f["post_version"] = version_facts(outcome)
			self.assertIn("not_approved", codes(approval.publishable(p, f)), outcome)

	def test_changed_after_approval(self):
		p, f = self.good()
		p["content_hash"] = "h2"
		self.assertEqual(codes(approval.publishable(p, f)), ["changed_after_approval"])
		p["approval_hash"] = None
		self.assertEqual(codes(approval.publishable(p, f)), ["changed_after_approval"])

	def test_version_is_no_longer_current(self):
		p, f = self.good()
		f["post_version"] = {**f["post_version"], "is_current": 0}
		self.assertIn("not_current", codes(approval.publishable(p, f)))

	def test_a_newer_version_exists(self):
		p, f = self.good()
		f["version"] = {**f["version"], "name": "PC-00001-v2"}
		f["post_version"] = {**f["post_version"], "is_current": 0}
		got = codes(approval.publishable(p, f))
		self.assertIn("not_current", got)
		self.assertNotIn("gate_type", got)  # the gate reads the current version, not this old one

	def test_gate_must_still_pass(self):
		p, f = self.good()
		f["attestations"] = F.attestations(voice_ar=None)
		self.assertEqual(codes(approval.publishable(p, f)), ["gate_voice_ar"])

	def test_imported_approved_scheduled_piece_is_publishable_without_attestations(self):
		"""Switch day: the old system stored no attestation or reading rows for it."""
		p, f = self.good()
		f["piece"] = {**f["piece"], "legacy_gate_waived": 1, "stage": "Scheduled"}
		f["attestations"], f["reading"] = {}, None
		self.assertEqual(approval.publishable(p, f), [])
		# the checks it does not skip still hold
		g = dict(f)
		g["version"] = g["post_version"] = version_facts("")
		self.assertIn("not_approved", codes(approval.publishable(p, g)))
		p2, f2 = self.good()
		f2["piece"] = {**f2["piece"], "legacy_gate_waived": 1, "own_text": "cheap"}
		f2["attestations"], f2["reading"] = {}, None
		self.assertEqual(codes(approval.publishable(p2, f2)), ["gate_banned"])
		p3, f3 = self.good()
		f3["piece"] = {**f3["piece"], "legacy_gate_waived": 1}
		f3["studio_live"] = False
		self.assertIn("shadow_mode", codes(approval.publishable(p3, f3)))
		p4, f4 = self.good()
		p4["content_hash"] = "other"
		f4["piece"] = {**f4["piece"], "legacy_gate_waived": 1}
		self.assertIn("changed_after_approval", codes(approval.publishable(p4, f4)))

	def test_after_a_new_version_the_piece_is_gated_in_full(self):
		p, f = self.good()
		f["piece"] = {**f["piece"], "legacy_gate_waived": 0}
		f["attestations"], f["reading"] = {}, None
		self.assertEqual(
			set(codes(approval.publishable(p, f))),
			{"gate_read", "gate_voice_en", "gate_voice_ar", "gate_facts", "gate_type"},
		)

	def test_final_drop_never_publishes(self):
		p, f = self.good()
		f["verdict"] = {"phase": "final", "verdict": "DROP", "stale": 0}
		f["piece"] = {**f["piece"], "use": "Feed only"}
		self.assertEqual(codes(approval.publishable(p, f)), ["gate_sell"])

	def test_parked_piece(self):
		p, f = self.good()
		f["piece"] = {**f["piece"], "parked": "hold"}
		self.assertIn("parked", codes(approval.publishable(p, f)))

	def test_a_hand_posted_story_needs_no_review_outcome(self):
		p, f = self.good()
		p.update(studio_channel="Story", posting_mode="By hand")
		f["version"] = f["post_version"] = version_facts("")
		self.assertEqual(approval.publishable(p, f), [])

	def test_post_with_no_version(self):
		p, f = self.good()
		p["studio_version"] = None
		self.assertEqual(codes(approval.publishable(p, f)), ["no_version"])


class ApprovalSite(unittest.TestCase):
	"""In-memory site: a piece, its version and posts are rows; the facts are read back from them."""

	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("abdo@example.test", ["Studio Founder"])
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", None))
		self.notices = []
		self.review_checked = []
		# a paid-only piece reads its ad copy as the caption, so the gate passes with no post row at all
		row = F.piece(stage="In review", use="Paid only", ad_copy="Primary text")
		row["flavours"] = []
		self.site.add("Studio Piece", **row)
		self.site.add("Studio Version", name=V1, piece="PC-00001", review_outcome="", review_reason="", is_current=1)
		self.site.validators["Studio Version"] = self.version_controller
		self.site.validators["Social Post"] = self.post_controller
		self.post_extra = {}
		for target, name, repl in (
			(lifecycle_facts, "load_facts", self.load_facts),
			(lifecycle_facts, "users_with_role", lambda role: ["abdo@example.test"]),
			(lifecycle_facts, "owner_users", lambda piece: ["owner@example.test"]),
		):
			p = mock.patch.object(target, name, repl)
			p.start()
			self.addCleanup(p.stop)
		p = mock.patch.object(lifecycle.notify, "notify", lambda *a, **k: self.notices.append(a) or [])
		p.start()
		self.addCleanup(p.stop)

	def version_controller(self, doc):
		"""What the real controller does with the review fields: the founder check and the stamp."""
		before = self.site.row("Studio Version", doc.name)
		b = {f: before.get(f) for f in versions.REVIEW_FIELDS}
		a = {f: doc.get(f) for f in versions.REVIEW_FIELDS}
		errs = versions.review_change_errors(b, a, frappe.get_roles(), versions.is_published(doc.name))
		if errs:
			raise frappe.ValidationError("; ".join(errs))

	def post_controller(self, doc):
		doc.status = doc.workflow_state
		if doc.workflow_state == "Scheduled" and doc.flags.studio_approved_by:
			doc.approved_by = doc.flags.studio_approved_by
			doc.approval_hash = doc.content_hash

	def load_facts(self, name, piece=None):
		v = self.site.row("Studio Version", V1)
		posts = [
			{**F.post(name=r["name"], status=r["status"], slot_time=r.get("slot_time", "2026-12-01 20:00:00")), "studio_version": V1}
			for r in self.site.rows("Social Post")
		]
		caption = F.CAPTION if posts else "Primary text"
		atts = F.attestations(**{k: {"caption_hash": gate.caption_hash(caption)} for k, _ in gate.ATTESTATIONS})
		return F.facts(
			piece=piece or lifecycle_facts.piece_dict(name),
			version=version_facts(v["review_outcome"], reason=v.get("review_reason") or ""),
			posts=posts,
			attestations=atts,
			any_approved=v["review_outcome"] == "Approved",
		)

	def add_post(self, status, **kw):
		return self.site.add(
			"Social Post", **{"studio_version": V1, "studio_piece": "PC-00001", "status": status, "workflow_state": status,
			"content_hash": "h1", **kw},
		)["name"]

	def stage(self):
		return self.site.row("Studio Piece", "PC-00001")["stage"]

	def post(self, name):
		return self.site.row("Social Post", name)

	def outcome(self):
		return self.site.row("Studio Version", V1)["review_outcome"]


class TestApproveFixClear(ApprovalSite):
	def test_only_the_founder(self):
		for actor in (LEAD, {"roles": ["Studio Service"]}, {"roles": ["Studio Creator"]}):
			with self.assertRaises(StudioNotPermittedError):
				approval.approve(V1, actor)
			with self.assertRaises(StudioNotPermittedError):
				approval.fix(V1, actor, "x")
			with self.assertRaises(StudioNotPermittedError):
				approval.clear_review(V1, actor)
		self.assertEqual(self.outcome(), "")

	def test_approve_sets_the_outcome_and_the_piece_is_approved(self):
		out = approval.approve(V1, FOUNDER)
		self.assertEqual(self.outcome(), "Approved")
		self.assertEqual(out["stage"], "Approved")
		self.assertEqual(self.stage(), "Approved")

	def test_approve_schedules_the_pieces_dated_post(self):
		pid = self.add_post("Checked", preflight_ok=1)
		out = approval.approve(V1, FOUNDER)
		self.assertEqual(out["posts"]["scheduled"], [pid])
		row = self.post(pid)
		self.assertEqual(row["status"], "Scheduled")
		self.assertEqual(row["approved_by"], "abdo@example.test")
		self.assertEqual(row["approval_hash"], "h1")
		self.assertEqual(self.stage(), "Scheduled")

	def test_approve_stamps_a_scheduled_post_and_leaves_a_draft_for_scheduling(self):
		sched = self.add_post("Scheduled", approval_hash=None, approved_by=None)
		draft = self.add_post("Draft")
		unchecked = self.add_post("Checked", preflight_ok=0)
		out = approval.approve(V1, FOUNDER)
		self.assertEqual(out["posts"]["stamped"], [sched])
		self.assertEqual(self.post(sched)["approval_hash"], "h1")
		self.assertEqual(sorted(out["posts"]["pending"]), sorted([draft, unchecked]))
		self.assertEqual(self.post(draft)["status"], "Draft")

	def test_approve_moves_a_post_left_on_an_older_version_onto_the_approved_one(self):
		# PC-00387 (20 Dec 2026): v2 approved, its post still on v1, so the calendar kept asking for an approval
		self.site.add("Studio Version", name="PC-00001-v0", piece="PC-00001", review_outcome="", review_reason="", is_current=0)
		old = self.add_post("Draft", studio_version="PC-00001-v0")
		sched = self.add_post("Scheduled", studio_version="PC-00001-v0", approval_hash="h1")
		published = self.add_post("Published", studio_version="PC-00001-v0")
		out = approval.approve(V1, FOUNDER)
		self.assertEqual(sorted(out["posts"]["adopted"]), sorted([old, sched]))
		self.assertEqual((self.post(old)["studio_version"], self.post(old)["status"]), (V1, "Draft"))
		self.assertEqual((self.post(sched)["studio_version"], self.post(sched)["status"]), (V1, "Draft"))  # re-checked on the new files
		self.assertEqual(self.post(published)["studio_version"], "PC-00001-v0")  # history is never touched

	def test_a_post_that_will_not_schedule_never_breaks_the_approval(self):
		pid = self.add_post("Checked", preflight_ok=1)
		self.site.validators["Social Post"] = lambda doc: (_ for _ in ()).throw(frappe.ValidationError("preflight"))
		out = approval.approve(V1, FOUNDER)
		self.assertEqual(self.outcome(), "Approved")
		self.assertEqual(out["posts"]["errors"][0]["post"], pid)

	def test_approve_refuses_when_the_gate_fails(self):
		with mock.patch.object(lifecycle_facts, "load_facts", lambda n, p=None: F.facts(
				piece=F.piece(stage="In review"), version=version_facts(), attestations=F.attestations(facts=None))):
			with self.assertRaises(StudioGateError) as cm:
				approval.approve(V1, FOUNDER)
		self.assertEqual(codes(cm.exception.problems), ["gate_facts"])
		self.assertEqual(self.outcome(), "")
		self.assertEqual(self.stage(), "In review")

	def test_approve_twice_is_already_done(self):
		approval.approve(V1, FOUNDER)
		with self.assertRaises(StudioAlreadyDoneError):
			approval.approve(V1, FOUNDER)

	def test_approve_keeps_the_waiver(self):
		self.site.row("Studio Piece", "PC-00001")["legacy_gate_waived"] = 1
		with mock.patch.object(lifecycle_facts, "load_facts", lambda n, p=None: F.facts(
				piece=lifecycle_facts.piece_dict(n), version=version_facts(), attestations={}, reading=None)):
			approval.approve(V1, FOUNDER)
		self.assertEqual(self.site.row("Studio Piece", "PC-00001")["legacy_gate_waived"], 1)

	def test_fix_needs_a_reason(self):
		with self.assertRaises(StudioValidationError):
			approval.fix(V1, FOUNDER, "  ")
		self.assertEqual(self.outcome(), "")

	def test_fix_sends_the_piece_back_with_the_reason_and_tells_the_owner(self):
		out = approval.fix(V1, FOUNDER, "captions too small")
		self.assertEqual(self.outcome(), "Fix")
		self.assertEqual(self.site.row("Studio Version", V1)["review_reason"], "captions too small")
		self.assertEqual(out["stage"], "To edit")
		self.assertIn("Sent back: captions too small", self.site.row("Studio Piece", "PC-00001")["note"])
		self.assertEqual([n[0] for n in self.notices], ["sent_back"])
		with self.assertRaises(StudioAlreadyDoneError):
			approval.fix(V1, FOUNDER, "captions too small")

	def test_fix_from_approved_unschedules_unpublished_posts_and_leaves_published_ones(self):
		approval.approve(V1, FOUNDER)
		sched = self.add_post("Scheduled", approval_hash="h1", approved_by="abdo@example.test")
		checked = self.add_post("Checked", approval_hash="h1")
		failed = self.add_post("Failed", approval_hash="h1")
		publishing = self.add_post("Publishing", approval_hash="h1")
		cancelled = self.add_post("Cancelled")
		published = self.add_post("Published", approval_hash="h1", approved_by="abdo@example.test")
		# a published post locks the outcome in the controller; here the version is not locked yet
		with mock.patch.object(versions, "is_published", lambda name: False):
			out = approval.fix(V1, FOUNDER, "wrong captions")
		self.assertEqual(sorted(out["posts"]["withdrawn"]), sorted([sched, checked, failed]))
		self.assertEqual(out["posts"]["in_flight"], [publishing])
		for name in (sched, checked, failed):
			row = self.post(name)
			self.assertEqual((row["status"], row["workflow_state"]), ("Draft", "Draft"), name)
			self.assertIsNone(row["approval_hash"])
			self.assertIsNone(row["approved_by"])
		self.assertEqual(self.post(published)["status"], "Published")
		self.assertEqual(self.post(published)["approval_hash"], "h1")
		self.assertEqual(self.post(cancelled)["status"], "Cancelled")
		self.assertEqual(self.post(publishing)["status"], "Publishing")

	def test_fix_after_a_post_is_published_is_refused_and_touches_nothing(self):
		approval.approve(V1, FOUNDER)
		pid = self.add_post("Published")
		self.site.row("Studio Piece", "PC-00001")["stage"] = "Posted"
		with self.assertRaises(StudioGateError) as cm:
			approval.fix(V1, FOUNDER, "late")
		self.assertIn("locked", codes(cm.exception.problems))
		self.assertEqual(self.outcome(), "Approved")
		self.assertEqual(self.post(pid)["status"], "Published")

	def test_clear_review_withdraws_posts_and_puts_the_piece_back_in_review(self):
		approval.approve(V1, FOUNDER)
		pid = self.add_post("Scheduled", approval_hash="h1")
		out = approval.clear_review(V1, FOUNDER)
		self.assertEqual(self.outcome(), "")
		self.assertEqual(out["posts"]["withdrawn"], [pid])
		self.assertEqual(self.post(pid)["status"], "Draft")
		self.assertIsNone(self.post(pid)["approval_hash"])
		self.assertEqual(self.stage(), "In review")

	def test_clear_after_fix_puts_the_piece_back_in_review(self):
		approval.fix(V1, FOUNDER, "no")
		self.assertEqual(self.stage(), "To edit")
		# the version is not yet clean for the gate in this fake: the clear is the founder's undo
		approval.clear_review(V1, FOUNDER)
		self.assertEqual(self.outcome(), "")
		self.assertEqual(self.stage(), "In review")

	def test_clear_when_nothing_is_decided_is_already_done(self):
		with self.assertRaises(StudioAlreadyDoneError):
			approval.clear_review(V1, FOUNDER)

	def test_approved_to_fix_and_back_to_approved(self):
		approval.approve(V1, FOUNDER)
		approval.fix(V1, FOUNDER, "again")
		self.assertEqual(self.stage(), "To edit")
		approval.approve(V1, FOUNDER)  # he changed his mind: To edit with a Fix outcome may be approved
		self.assertEqual(self.outcome(), "Approved")
		self.assertEqual(self.stage(), "Approved")


class TestMoveBackToReview(ApprovalSite):
	def test_moving_an_approved_piece_back_withdraws_its_unpublished_posts(self):
		approval.approve(V1, FOUNDER)
		sched = self.add_post("Scheduled", approval_hash="h1", approved_by="abdo@example.test")
		checked = self.add_post("Checked", approval_hash="h1")
		published = self.add_post("Published", approval_hash="h1")
		with mock.patch.object(versions, "is_published", lambda name: False):
			lifecycle.move("PC-00001", "In review", {"roles": ["Studio Marketing Lead"], "person": "ali"}, "Caption changed")
		self.assertEqual(self.outcome(), "")
		for name in (sched, checked):
			row = self.post(name)
			self.assertEqual((row["status"], row["workflow_state"]), ("Draft", "Draft"), name)
			self.assertIsNone(row["approval_hash"])
		self.assertEqual(self.post(published)["status"], "Published")
		# nothing publishable is left for that version
		for name in (sched, checked):
			post = {**self.post(name), "studio_piece": "PC-00001", "studio_version": V1}
			facts = self.load_facts("PC-00001")
			facts["post_version"] = facts["version"]
			facts["studio_live"] = True
			self.assertTrue(approval.publishable(post, facts))


class TestEffectsOutsideThisModule(ApprovalSite):
	"""The Version controller calls ``apply_effects`` for a change made by a form edit or the REST API."""

	def test_an_outcome_set_elsewhere_still_stamps_and_restages(self):
		pid = self.add_post("Checked", preflight_ok=1)
		self.site.set_value("Studio Version", V1, "review_outcome", "Approved")
		out = approval.apply_effects(V1, "", "abdo@example.test")
		self.assertEqual(out["posts"]["scheduled"], [pid])
		self.assertEqual(self.site.row("Studio Piece", "PC-00001")["stage"], "Scheduled")  # the post controller moved it when it was scheduled

	def test_an_outcome_taken_away_elsewhere_withdraws_the_posts(self):
		pid = self.add_post("Scheduled", approval_hash="h1")
		self.site.set_value("Studio Version", V1, "review_outcome", "")
		out = approval.apply_effects(V1, "Approved")
		self.assertEqual(out["posts"]["withdrawn"], [pid])
		self.assertEqual(self.post(pid)["status"], "Draft")

	def test_idempotent(self):
		pid = self.add_post("Scheduled", approval_hash="h1")
		self.site.set_value("Studio Version", V1, "review_outcome", "Fix")
		approval.apply_effects(V1, "Approved")
		again = approval.apply_effects(V1, "Approved")
		self.assertEqual(again["posts"]["withdrawn"], [])
		self.assertEqual(self.post(pid)["status"], "Draft")

	def test_reset_review_clears_an_unpublished_outcome_and_withdraws(self):
		pid = self.add_post("Scheduled", approval_hash="h1")
		self.site.set_value("Studio Version", V1, {"review_outcome": "Approved", "reviewed_by": "abdo@example.test"})
		approval.reset_review({"name": V1})
		self.assertEqual(self.outcome(), "")
		self.assertIsNone(self.site.row("Studio Version", V1)["reviewed_by"])
		self.assertEqual(self.post(pid)["status"], "Draft")

	def test_reset_review_leaves_a_published_version_alone(self):
		self.add_post("Published")
		self.site.set_value("Studio Version", V1, "review_outcome", "Approved")
		approval.reset_review(V1)
		self.assertEqual(self.outcome(), "Approved")


if __name__ == "__main__":
	unittest.main()
