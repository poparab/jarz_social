"""Review is open, Approve stays guarded (founder, 21 Dec 2026, option B; contract 1.23).

Entering In review needs only a version (and a slot for a piece with no campaign). Approve needs a final, not stale
verdict on that exact version that is a RUN, plus every machine check. The review item and the to-approve rows say why
Approve is off (``approve_problems``) and whether the sell judge has spoken (``judged``)."""

from __future__ import annotations

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.api.studio import inbox, review
from jarz_social.services.studio import approval, gate, lifecycle
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._facts import codes
from jarz_social.tests.studio.contract import assert_matches_shape
from jarz_social.tests.studio.test_lifecycle import LifecycleSite
from jarz_social.tests.studio.test_restructure_c_api import P188, V163, V188, ReviewCase

V1, V2 = "PC-00001-v1", "PC-00001-v2"
RUN = {"phase": "final", "verdict": "RUN", "stale": 0}


def entry(piece, **over):
	f = F.facts(piece=piece, **over)
	return gate.gate_problems(piece, "In review", f)


class TestEntry(unittest.TestCase):
	def test_a_campaign_piece_enters_with_no_verdict_and_no_date(self):
		p = F.piece(campaign="CMP-00001")
		self.assertEqual(entry(p, verdict=None, posts=[]), [])

	def test_a_dated_piece_enters_with_no_verdict(self):
		self.assertEqual(entry(F.piece(), verdict=None), [])

	def test_no_final_verdict_of_any_kind_is_needed(self):
		for v in (
			None,
			{"phase": "script", "verdict": "RUN", "stale": 0},
			{"phase": "final", "verdict": "FIX", "stale": 0},
			{"phase": "final", "verdict": "RUN", "stale": 1},
			{"phase": "final", "verdict": "RUN", "stale": 0, "version": "PC-00001-v0"},
		):
			self.assertEqual(entry(F.piece(), verdict=v), [], v)

	def test_the_machine_checks_do_not_hold_it_back(self):
		self.assertEqual(entry(F.piece(), verdict=None, attestations={}, reading=None), [])

	def test_a_piece_with_no_version_is_refused(self):
		self.assertIn("no_version", codes(entry(F.piece(campaign="CMP-00001"), version=None)))
		self.assertIn("no_version", codes(entry(F.piece(), version=None)))

	def test_a_piece_with_no_campaign_and_no_slot_is_refused(self):
		self.assertIn("no_slot", codes(entry(F.piece(), posts=[])))
		self.assertIn("no_slot", codes(entry(F.piece(), posts=[F.post(slot_time=None)], verdict=None)))

	def test_the_earlier_stages_keep_the_sell_rule(self):
		p = F.piece(stage="Script", route="Flow 3D static", skip_shoot_reason="stock")
		f = F.facts(piece=p, verdict=None, shots=[])
		self.assertIn("sell_needed", codes(gate.gate_problems(p, "To edit", f)))
		p = F.piece(stage="Idea")
		self.assertNotIn("sell_needed", codes(gate.gate_problems(p, "Script", F.facts(piece=p, verdict=None))))


class TestApproveGuard(unittest.TestCase):
	def problems(self, verdict, version=V1, **over):
		piece = F.piece(stage="In review")
		f = F.facts(piece=piece, verdict=verdict, **over)
		v = {"name": version, "review_outcome": "", "is_current": 1}
		return approval.approve_problems(piece, v, f)

	def test_no_verdict_waits_for_the_judge(self):
		got = self.problems(None)
		self.assertEqual(codes(got), ["waiting_for_judge"])
		self.assertEqual(got[0]["message"], "Waiting for the sell judge")

	def test_a_stale_verdict_waits_for_the_judge(self):
		self.assertEqual(codes(self.problems({**RUN, "stale": 1, "version": V1})), ["waiting_for_judge"])

	def test_a_script_verdict_waits_for_the_judge(self):
		self.assertEqual(codes(self.problems({**RUN, "phase": "script", "version": V1})), ["waiting_for_judge"])

	def test_a_verdict_for_an_older_version_never_counts(self):
		f_version = {"name": V2, "is_current": 1, "review_outcome": "", "review_reason": "", "n_frames": 0}
		piece = F.piece(stage="In review")
		on_v2 = F.attestations(**{k: {"version": V2} for k, _ in gate.ATTESTATIONS})
		f = F.facts(piece=piece, version=f_version, verdict={**RUN, "version": V1}, attestations=on_v2)
		got = approval.approve_problems(piece, {"name": V2, "review_outcome": "", "is_current": 1}, f)
		self.assertEqual(codes(got), ["waiting_for_judge"])

	def test_a_judged_fix_or_drop_names_the_verdict(self):
		for verdict in ("FIX", "DROP"):
			got = self.problems({**RUN, "verdict": verdict, "version": V1})
			self.assertEqual(codes(got), ["gate_sell"], verdict)

	def test_a_failing_machine_check_stops_it_even_with_a_run(self):
		got = self.problems({**RUN, "version": V1}, attestations=F.attestations(type=None))
		self.assertEqual(codes(got), ["gate_type"])

	def test_a_passing_final_run_on_the_current_version_allows_it(self):
		self.assertEqual(self.problems({**RUN, "version": V1}), [])


class TestAutoMove(unittest.TestCase):
	def derive(self, piece, **over):
		return lifecycle.derive_stage(piece, F.facts(piece=piece, **over))

	def test_a_campaign_piece_with_a_new_version_lands_in_review_unjudged(self):
		p = F.piece(stage="To edit", campaign="CMP-00001")
		self.assertEqual(self.derive(p, verdict=None, posts=[]), "In review")

	def test_a_piece_with_a_dated_post_lands_in_review_unjudged(self):
		self.assertEqual(self.derive(F.piece(stage="To edit"), verdict=None), "In review")

	def test_a_piece_with_no_slot_and_no_campaign_stays(self):
		self.assertEqual(self.derive(F.piece(stage="To edit"), verdict=None, posts=[]), "To edit")

	def test_a_piece_with_no_version_stays(self):
		self.assertEqual(self.derive(F.piece(stage="To edit", campaign="CMP-00001"), version=None), "To edit")

	def test_the_send_back_loop_v1_to_v2(self):
		# v1 judged RUN, founder sends it back (Fix): the piece waits in To edit.
		p = F.piece(stage="In review", campaign="CMP-00001")
		v1 = {"name": V1, "is_current": 0, "review_outcome": "Fix", "review_reason": "x", "n_frames": 0}
		self.assertEqual(self.derive(p, version=v1, verdict={**RUN, "version": V1}, posts=[]), "To edit")
		# v2 arrives: it enters review at once, and v1's RUN does not let v2 be approved.
		p = F.piece(stage="To edit", campaign="CMP-00001")
		v2 = {"name": V2, "is_current": 1, "review_outcome": "", "review_reason": "", "n_frames": 0}
		facts = F.facts(piece=p, version=v2, verdict={**RUN, "version": V1}, posts=[])
		self.assertEqual(lifecycle.derive_stage(p, facts), "In review")
		p = F.piece(stage="In review", campaign="CMP-00001")
		on_v2 = F.attestations(**{k: {"version": V2} for k, _ in gate.ATTESTATIONS})  # v2's own checks are in
		facts = F.facts(piece=p, version=v2, verdict={**RUN, "version": V1}, attestations=on_v2)
		got = approval.approve_wire(p, {"name": V2, "review_outcome": "", "is_current": 1}, facts)
		self.assertFalse(got["judged"])
		self.assertEqual([x["code"] for x in got["approve_problems"]], ["waiting_for_judge"])
		# the judge speaks on v2: Approve opens.
		facts = F.facts(piece=p, version=v2, verdict={**RUN, "version": V2}, attestations=on_v2)
		got = approval.approve_wire(p, {"name": V2, "review_outcome": "", "is_current": 1}, facts)
		self.assertTrue(got["judged"])
		self.assertEqual(got["approve_problems"], [])


class TestAutoMoveOnVersionAdded(LifecycleSite):
	def test_a_new_version_on_a_campaign_piece_with_no_verdict_goes_to_review(self):
		name = self.piece("To edit", campaign="CMP-00001")
		self.facts = F.facts(verdict=None, posts=[])
		self.assertEqual(lifecycle.on_version_added({"piece": name, "name": "PC-00001-v2"}), "In review")
		self.assertEqual(self.stage(), "In review")
		self.assertEqual(self.events(), ["version_waiting"])


class TestApproveWire(unittest.TestCase):
	def test_the_wire_is_what_approve_runs(self):
		piece = F.piece(stage="In review")
		v = {"name": V1, "review_outcome": "", "is_current": 1}
		for verdict in (None, {**RUN, "version": V1}, {**RUN, "verdict": "FIX", "version": V1}, {**RUN, "stale": 1}):
			f = F.facts(piece=piece, verdict=verdict)
			want = [{"code": p["code"], "line": p["message"]} for p in approval.approve_problems(piece, v, f)]
			got = approval.approve_wire(piece, v, f)
			self.assertEqual(got["approve_problems"], want)
			self.assertEqual(got["judged"], bool(verdict and not verdict.get("stale")))

	def test_an_older_version_is_not_judged_and_cannot_be_approved(self):
		piece = F.piece(stage="In review")
		f = F.facts(piece=piece, version={"name": V2, "is_current": 1, "review_outcome": "", "review_reason": "", "n_frames": 0}, verdict={**RUN, "version": V1})
		got = approval.approve_wire(piece, {"name": V1, "review_outcome": "", "is_current": 0}, f)
		self.assertFalse(got["judged"])
		self.assertEqual([x["code"] for x in got["approve_problems"]], ["not_current"])


class TestWireJudging(ReviewCase):
	def set_verdict(self, **kw):
		self.site.row("Studio Verdict", "VRD-000564").update(**kw)

	def test_queue_rows_carry_the_fields(self):
		for r in self.queue()["items"]:
			self.assertIsInstance(r["approve_problems"], list)
			self.assertIsInstance(r["judged"], bool)

	def test_no_verdict_for_the_version_waits_for_the_judge(self):
		self.set_verdict(version="PC-00188-v0")
		row = next(r for r in self.queue()["items"] if r["id"] == V188)
		self.assertFalse(row["judged"])
		self.assertIn({"code": "waiting_for_judge", "line": "Waiting for the sell judge"}, row["approve_problems"])
		item = self.call(review.item, version_id=V188)
		assert_matches_shape(item, "review.item")
		self.assertFalse(item["judged"])
		self.assertEqual([p["code"] for p in item["approve_problems"] if p["code"] == "waiting_for_judge"], ["waiting_for_judge"])
		card = next(c for c in self.call(inbox.to_approve)["items"] if c["version"]["id"] == V188)
		self.assertFalse(card["judged"])
		self.assertEqual(card["approve_problems"], item["approve_problems"])

	def test_a_stale_verdict_is_not_judged(self):
		self.set_verdict(stale=1)
		item = self.call(review.item, version_id=V188)
		self.assertFalse(item["judged"])
		self.assertIn("waiting_for_judge", [p["code"] for p in item["approve_problems"]])

	def test_a_judged_item_matches_the_queue_row(self):
		item = self.call(review.item, version_id=V188)
		row = next(r for r in self.queue()["items"] if r["id"] == V188)
		self.assertTrue(item["judged"])
		self.assertEqual(item["approve_problems"], row["approve_problems"])
		self.assertEqual(item["judged"], row["judged"])
		self.assertNotIn("waiting_for_judge", [p["code"] for p in item["approve_problems"]])

	def test_an_older_version_is_not_judged(self):
		item = self.call(review.item, version_id="PC-00163-v1")
		self.assertFalse(item["judged"])
		self.assertIn("not_current", [p["code"] for p in item["approve_problems"]])


if __name__ == "__main__":
	unittest.main()
