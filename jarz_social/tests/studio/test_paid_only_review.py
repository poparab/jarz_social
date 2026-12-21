"""Paid only pieces in review (studio/paid-review): the gate asks for no slot, Organic mode shows them where they wait,
the approvals list groups them under their own heading, search finds a piece by its id, and the one-off re-stage."""

from __future__ import annotations

import unittest
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import gate, inbox_api, lifecycle, paid_only_restage, pieces_api, words
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._facts import codes


class TestNoSlotRule(unittest.TestCase):
	def problems(self, piece, posts=()):
		f = F.facts(piece=piece, posts=list(posts))
		return gate.gate_problems(piece, "In review", f)

	def test_a_paid_only_piece_needs_no_post(self):
		p = F.piece(use="Paid only", ad_copy=F.CAPTION)
		self.assertNotIn("no_slot", codes(self.problems(p)))

	def test_every_other_use_still_needs_a_slot(self):
		for use in ("Feed only", "Feed + paid", "Trial only", "Trial + paid"):
			p = F.piece(use=use)
			self.assertIn("no_slot", codes(self.problems(p)), use)

	def test_a_paid_only_piece_keeps_every_other_check(self):
		p = F.piece(use="Paid only", ad_copy=F.CAPTION)
		f = F.facts(piece=p, posts=[], version=None)
		self.assertIn("no_version", codes(gate.gate_problems(p, "In review", f)))
		f = F.facts(piece=p, posts=[], verdict=None)
		self.assertNotIn("sell_needed", codes(gate.gate_problems(p, "In review", f)))  # review is open

	def test_the_stage_rule_moves_a_paid_only_piece_from_to_edit_to_in_review(self):
		p = F.piece(use="Paid only", ad_copy=F.CAPTION, stage="To edit")
		f = F.facts(piece=p, posts=[])
		self.assertEqual(lifecycle.derive_stage(p, f), "In review")
		q = F.piece(use="Feed + paid", stage="To edit")
		self.assertEqual(lifecycle.derive_stage(q, F.facts(piece=q, posts=[])), "To edit")


class TestOrganicMode(unittest.TestCase):
	def test_organic_keeps_a_paid_only_piece_only_where_it_waits_for_a_person(self):
		rows = [{"name": f"PC-{i}", "use": "Paid only", "stage": s} for i, s in enumerate(("To edit", "In review", "Approved", "Idea"))]
		rows.append({"name": "PC-x", "use": "Feed only", "stage": "Approved"})
		kept = [r["stage"] for r in pieces_api._in_mode(rows, "organic") if r["use"] == "Paid only"]
		self.assertEqual(kept, ["To edit", "In review"])
		self.assertEqual(len(pieces_api._in_mode(rows, "organic")), 3)
		self.assertEqual(len(pieces_api._in_mode(rows, None)), 5)  # no mode keeps everything

	def test_the_filter_excludes_only_paid_only_pieces_at_other_stages(self):
		seen = {}

		def fake_get_all(doctype, filters=None, fields=None, **kw):
			seen.update(filters)
			return [{"name": "PC-00001"}, {"name": "PC-00002"}]

		with mock.patch.object(pieces_api, "get_all", fake_get_all):
			f = pieces_api._filters(mode="organic")
		self.assertEqual(seen, {"use": "Paid only", "stage": ["not in", ["To edit", "In review"]]})
		self.assertEqual(f["name"], ["not in", ["PC-00001", "PC-00002"]])
		self.assertNotIn("use", f)
		with mock.patch.object(pieces_api, "get_all", lambda *a, **k: []):
			self.assertNotIn("name", pieces_api._filters(mode="organic"))
			self.assertNotIn("name", pieces_api._filters(mode=None))


class TestSearchById(unittest.TestCase):
	def test_the_search_covers_the_piece_id(self):
		for text in ("PC-01160", "01160", "1160"):
			ors = pieces_api._or_filters(text)
			self.assertIn(["name", "like", f"%{text}%"], ors)
		self.assertIn(["legacy_id", "like", "%cx-188%"], pieces_api._or_filters("cx-188"))
		self.assertIsNone(pieces_api._or_filters("  "))


class TestApproveGroup(unittest.TestCase):
	def test_a_paid_only_card_names_its_group_in_both_languages(self):
		self.assertTrue(inbox_api.for_ads({"use": "Paid only"}))
		self.assertFalse(inbox_api.for_ads({"use": "Feed + paid"}))
		self.assertEqual(words.line("inbox.group_ads"), "For ads (no date)")

	def test_approving_a_paid_only_piece_asks_for_no_post(self):
		from jarz_social.services.studio import approval

		p = F.piece(use="Paid only", ad_copy=F.CAPTION, stage="In review")
		f = F.facts(piece=p, posts=[])
		self.assertEqual(approval.approve_problems(p, f["version"], f), [])


class TestRestageNudge(unittest.TestCase):
	def run_with(self, derived, dry_run=0):
		calls = []
		with (
			mock.patch.object(paid_only_restage, "candidates", lambda: ["PC-1", "PC-2", "PC-3"]),
			mock.patch.object(lifecycle, "verify_stage", lambda n: {"piece": n, "stage": "To edit", "derived": derived[n]} if derived[n] else None),
			mock.patch.object(lifecycle, "restage", lambda n: calls.append(n)),
			mock.patch.object(paid_only_restage.frappe.db, "commit", lambda: None, create=True),
		):
			out = paid_only_restage.run(dry_run=dry_run)
		return out, calls

	def test_it_moves_only_pieces_the_rule_sends_to_in_review(self):
		out, calls = self.run_with({"PC-1": "In review", "PC-2": "Approved", "PC-3": None})
		self.assertEqual((out["moved"], calls, out["checked"]), (["PC-1"], ["PC-1"], 3))

	def test_a_dry_run_writes_nothing(self):
		out, calls = self.run_with({"PC-1": "In review", "PC-2": None, "PC-3": None}, dry_run=1)
		self.assertEqual((out["moved"], calls, out["dry_run"]), (["PC-1"], [], 1))


if __name__ == "__main__":
	unittest.main()
