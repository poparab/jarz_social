import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe

from jarz_social.services.studio import references as r

VE = frappe.ValidationError


class TestCompetitor(unittest.TestCase):
	def test_group(self):
		with self.assertRaises(VE):
			r.validate_competitor("us", "US", "Active", "")
		r.validate_competitor("oom", "UK", "Active", "")

	def test_removed_needs_why(self):
		with self.assertRaises(VE):
			r.validate_competitor("eg-cafe", "EG", "Removed", " ")
		r.validate_competitor("eg-cafe", "EG", "Removed", "closed")


class TestStatus(unittest.TestCase):
	def test_free_moves(self):
		for a in ("New", "Shortlisted", "For a shoot"):
			self.assertEqual(r.resolve_status(a, 0, 0, "Dropped", ["Studio Creator"]), a)

	def test_unknown(self):
		with self.assertRaises(VE):
			r.resolve_status("Queued", 0, 0)

	def test_remade_needs_made(self):
		with self.assertRaises(VE):
			r.resolve_status("Remade", 0, 1)
		self.assertEqual(r.resolve_status("Remade", 1, 0), "Remade")

	def test_made_forces_remade_unless_dropped(self):
		self.assertEqual(r.resolve_status("New", 2, 0), "Remade")
		self.assertEqual(r.resolve_status("Dropped", 2, 1, roles=["Studio Founder"]), "Dropped")

	def test_dropped_needs_note(self):
		with self.assertRaises(VE):
			r.resolve_status("Dropped", 0, 0, roles=["Studio Founder"])

	def test_creator_cannot_drop(self):
		with self.assertRaises(frappe.PermissionError):
			r.resolve_status("Dropped", 0, 1, "New", ["Studio Creator"])
		# already dropped, creator edits a note: fine
		self.assertEqual(r.resolve_status("Dropped", 0, 1, "Dropped", ["Studio Creator"]), "Dropped")
		self.assertEqual(r.resolve_status("Dropped", 0, 1, "New", [], privileged=True), "Dropped")


class TestRemake(unittest.TestCase):
	def test_rules(self):
		self.assertEqual(r.remake_rule("oom", "UK", True), "ok")
		self.assertEqual(r.remake_rule("eg-cafe", "EG", True), "learn")
		self.assertEqual(r.remake_rule(None, "EG", False, "ok"), "learn")
		self.assertEqual(r.remake_rule(None, "UK", False, "ok"), "ok")
		self.assertEqual(r.remake_rule(None, None, False), "")


class TestFields(unittest.TestCase):
	def test_ranges(self):
		r.validate_ranges({"format_no": 14, "hook_no": 1, "aware": 5})
		r.validate_ranges({})
		for f, v in (("format_no", 15), ("hook_no", 13), ("aware", 6), ("aware", -1)):
			with self.assertRaises(VE):
				r.validate_ranges({f: v})

	def test_metrics(self):
		r.validate_metrics("")
		r.validate_metrics('{"views": 10, "lift": 1.5}')
		for bad in ("{", "[1]", '{"views": "10"}', '{"views": true}'):
			with self.assertRaises(VE):
				r.validate_metrics(bad)

	def test_made_rows(self):
		r.validate_made_rows([{"version": "V1"}, {"asset": "A1"}])
		for row in ({}, {"version": "V", "asset": "A"}):
			with self.assertRaises(VE):
				r.validate_made_rows([row])

	def test_protected(self):
		self.assertIn("status", r.PROTECTED_ON_UPSERT)


if __name__ == "__main__":
	unittest.main()
