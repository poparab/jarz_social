"""The piece, version and post wires agree with the lifecycle: the ``actions`` and ``next_moves`` a person gets are
what ``lifecycle.allowed_moves`` / ``move_problems`` and the ``approval`` rules say, not a private copy."""

from __future__ import annotations

import unittest

from jarz_social.api.studio import calendar, pieces, versions
from jarz_social.services.studio import actor as actors
from jarz_social.services.studio import approval, gate, lifecycle, lifecycle_facts
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_matches_shape

PIECES = ("PC-00163", "PC-00188", "PC-00004", "PC-00001", "PC-00002", "PC-00003")


class Case(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site

	def login(self, who):
		self.site.login(USERS[who], ROLES[who])

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)


class TestPieceMatchesLifecycle(Case):
	def test_actions_and_next_moves_follow_allowed_moves_and_move_problems(self):
		checked = 0
		for who in ROLES:
			self.login(who)
			me = lifecycle.make_actor()
			for pid in PIECES:
				out = self.call(pieces.get, piece_id=pid)
				if out is None:
					continue  # not this person's to see
				assert_matches_shape(out, "pieces.get")
				facts = lifecycle_facts.load_facts(pid)
				allowed = lifecycle.allowed_moves(facts["piece"], me, facts)
				names = {a["action"] for a in allowed}
				for action in ("move", "park", "unpark"):
					self.assertEqual(action in out["actions"], action in names, (who, pid, action))
				moves = [a for a in allowed if a["action"] == "move"]
				self.assertEqual([m["to"] for m in out["next_moves"]], [m["to"] for m in moves], (who, pid))
				for shown in out["next_moves"]:
					problems = lifecycle.move_problems(facts["piece"], shown["to"], me, facts)
					self.assertEqual(shown["enabled"], not problems, (who, pid, shown["to"]))
					self.assertEqual([p["code"] for p in shown["problems"]], [p["code"] for p in problems])
				checked += 1
				# the summary a list gives agrees with the full piece
				listed = {p["id"]: p for p in self.call(pieces.list, limit=100)["items"]}
				if pid in listed:
					self.assertEqual(listed[pid]["actions"], out["actions"], (who, pid))
		self.assertGreater(checked, 8)

	def test_the_gate_on_the_page_is_the_machine_gate(self):
		self.login("ali")
		out = self.call(pieces.get, piece_id="PC-00163")
		facts = lifecycle_facts.load_facts("PC-00163")
		report = gate.gate_report(facts["version"], facts)
		self.assertEqual(out["gate"]["ok"], report["ok"])
		self.assertEqual([c["key"] for c in out["gate"]["checks"]], [c["key"] for c in report["checks"]])
		self.assertEqual(out["gate"]["fails"], report["fails"])


class TestVersionMatchesApproval(Case):
	def test_review_actions_follow_the_approval_rules(self):
		for who in ROLES:
			self.login(who)
			for vid, pid in (("PC-00163-v2", "PC-00163"), ("PC-00163-v1", "PC-00163"), ("PC-00188-v1", "PC-00188")):
				out = self.call(versions.get, version_id=vid)
				if out is None:
					continue
				assert_matches_shape(out, "versions.get")
				row = self.site.row("Studio Version", vid)
				piece = lifecycle_facts.piece_dict(pid)
				founder = actors.can_approve(actors.user_roles(), piece.get("format"))  # the Lead: statics (21 Dec 2026)
				published = any(
					r.get("studio_version") == vid and r.get("status") == "Published" for r in self.site.rows("Social Post")
				)
				can = founder and not published and bool(row.get("is_current"))
				outcome = row.get("review_outcome") or ""
				want = {
					"approve": can and outcome != "Approved" and not approval.approve_state_problems(piece, row),
					"fix": can and outcome != "Fix" and not approval.fix_problems(piece, "why", published),
					"clear_review": can and bool(outcome),
				}
				for action, expected in want.items():
					self.assertEqual(action in out["actions"], expected, (who, vid, action))

	def test_the_founder_sees_approve_on_the_version_in_review_and_the_lead_only_on_a_static(self):
		self.login("abdelrahman")
		self.assertIn("approve", self.call(versions.get, version_id="PC-00163-v2")["actions"])
		self.assertNotIn("approve", self.call(versions.get, version_id="PC-00163-v1")["actions"])  # not current
		self.login("ali")  # the Marketing Lead (21 Dec 2026): PC-00163 is a static
		self.assertIn("approve", self.call(versions.get, version_id="PC-00163-v2")["actions"])
		self.login("kareem")
		self.assertNotIn("approve", self.call(versions.get, version_id="PC-00163-v2")["actions"])


class TestPostChecksMatchPublishable(Case):
	def test_post_checks_are_the_publishable_problems(self):
		self.login("ali")
		post_id = "SP-2026-00218"
		out = self.call(calendar.post_get, post_id=post_id)
		post, facts = lifecycle_facts.load_post_facts(post_id)
		expected = [
			p["code"]
			for p in approval.publishable(post, facts)
			if p["code"] not in ("shadow_mode", "not_scheduled", "changed_after_approval")  # said once, by not_approved
		]
		self.assertEqual([c["code"] for c in out["checks"]], expected)

	def test_a_post_that_is_history_reports_no_pre_publish_problems(self):
		self.login("ali")
		post_id = "SP-2026-00218"
		self.assertTrue(any(c["code"].startswith("gate_") for c in self.call(calendar.post_get, post_id=post_id)["checks"]))
		pre = ("not_approved", "changed_after_approval", "no_version")
		for status in ("Published", "Cancelled"):
			self.site.row("Social Post", post_id)["status"] = status
			out = self.call(calendar.post_get, post_id=post_id)
			left = [c["code"] for c in out["checks"] if c["code"] in pre or c["code"].startswith("gate_")]
			self.assertEqual(left, [], status)
			post, facts = lifecycle_facts.load_post_facts(post_id)
			# the publisher still refuses it, but only for the status
			self.assertEqual([p["code"] for p in approval.publishable(post, facts)], ["not_scheduled"], status)

	def test_the_approval_check_and_the_version_label_cannot_disagree(self):
		self.login("ali")
		post_id = "SP-2026-00218"
		vrow = self.site.row("Studio Version", "PC-00163-v2")
		prow = self.site.row("Social Post", post_id)
		prow["status"], prow["approval_hash"], prow["content_hash"] = "Scheduled", "a", "b"
		for outcome in ("Approved", "Fix", None):
			vrow["review_outcome"] = outcome
			out = self.call(calendar.post_get, post_id=post_id)
			codes = [c["code"] for c in out["checks"]]
			label_approved = out["version"]["review_outcome"] == "Approved"
			self.assertEqual(label_approved, outcome == "Approved")
			self.assertEqual("not_approved" in codes, not label_approved, outcome)
			self.assertEqual("changed_after_approval" in codes, label_approved, outcome)
			if label_approved:
				self.assertNotIn("Not approved", " ".join(c["message"] for c in out["checks"]))


if __name__ == "__main__":
	unittest.main()
