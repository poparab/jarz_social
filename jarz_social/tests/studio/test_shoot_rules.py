import unittest
from datetime import datetime

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe

from jarz_social.services.studio import shoot as r

VE = frappe.ValidationError


class TestShoot(unittest.TestCase):
	def test_status_values(self):
		for s in r.SHOOT_STATUSES:
			if s != "Ready":
				r.validate_shoot(s, None)
		with self.assertRaises(VE):
			r.validate_shoot("Wrapped", None)

	def test_ready_needs_date(self):
		with self.assertRaises(VE):
			r.validate_shoot("Ready", "")
		r.validate_shoot("Ready", "2026-12-01")

	def test_token_shape_and_uniqueness(self):
		a, b = r.new_share_token(), r.new_share_token()
		self.assertEqual(len(a), 32)
		self.assertNotEqual(a, b)
		int(a, 16)

	def test_token_generated_on_first_save(self):
		self.assertEqual(len(r.share_token_for_save(None, None, [])), 32)
		self.assertEqual(len(r.share_token_for_save("", "", ["Studio Creator"])), 32)

	def test_token_kept_and_restored(self):
		self.assertEqual(r.share_token_for_save("abc", "abc", ["Studio Creator"]), "abc")
		# a cleared token on an existing shoot keeps the old one
		self.assertEqual(r.share_token_for_save("", "abc", ["Studio Creator"]), "abc")

	def test_token_change_only_by_founder(self):
		with self.assertRaises(frappe.PermissionError):
			r.share_token_for_save("new", "old", ["Studio Marketing Lead"])
		self.assertEqual(r.share_token_for_save("new", "old", ["Studio Founder"]), "new")
		self.assertEqual(r.share_token_for_save("new", "old", [], privileged=True), "new")

	def test_regenerate(self):
		with self.assertRaises(frappe.PermissionError):
			r.regenerate_share_token(["Studio Creator"])
		self.assertEqual(len(r.regenerate_share_token(["System Manager"])), 32)


class TestBrief(unittest.TestCase):
	def test_has_brief(self):
		self.assertFalse(r.shot_has_brief({"what": " ", "brief_why": None}))
		self.assertTrue(r.shot_has_brief({"what": "Pour"}))
		self.assertTrue(r.shot_has_brief({"brief_light": "window"}))

	def test_missing_skips_archived(self):
		shots = [
			{"name": "SHOT-1", "what": "x"},
			{"name": "SHOT-2"},
			{"name": "SHOT-3", "archived": 1},
		]
		self.assertEqual(r.shots_missing_brief(shots), ["SHOT-2"])

	def test_ready_requires_briefs_only_at_ready(self):
		r.assert_every_shot_has_brief("Prep", [{"name": "S"}])
		with self.assertRaises(VE):
			r.assert_every_shot_has_brief("Ready", [{"name": "S"}])
		r.assert_every_shot_has_brief("Ready", [{"name": "S", "brief_why": "y"}])


class TestShot(unittest.TestCase):
	def test_pieces_unique(self):
		r.validate_shot_pieces([{"piece": "PC-1"}, {"piece": "PC-2"}])
		with self.assertRaises(VE):
			r.validate_shot_pieces([{"piece": "PC-1"}, {"piece": "PC-1"}])
		with self.assertRaises(VE):
			r.validate_shot_pieces([{"piece": ""}])

	def test_tick(self):
		now = datetime(2026, 11, 25, 10)
		self.assertEqual(r.tick_fields(0, "x", now, "p", now), (None, None))
		self.assertEqual(r.tick_fields(1, None, None, "ali", now), ("ali", now))
		self.assertEqual(r.tick_fields(1, "reem", now, "ali", now), ("reem", now))
		with self.assertRaises(VE):
			r.tick_fields(1, None, None, None, now)


class TestRefLink(unittest.TestCase):
	def test_exactly_one_of_shot_piece(self):
		with self.assertRaises(VE):
			r.validate_ref_link({"reference": "ad-1"})
		with self.assertRaises(VE):
			r.validate_ref_link({"reference": "ad-1", "shot": "S", "piece": "P"})
		self.assertEqual(r.validate_ref_link({"reference": "ad-1", "shot": "S"})["real"], 1)

	def test_gen_is_not_real(self):
		self.assertEqual(r.validate_ref_link({"reference": "gen-x", "piece": "P"})["real"], 0)

	def test_grade_needs_judge(self):
		with self.assertRaises(VE):
			r.validate_ref_link({"reference": "a", "piece": "P", "grade": "strong"})
		r.validate_ref_link({"reference": "a", "piece": "P", "grade": "weak", "judged_by": "claude"})
		with self.assertRaises(VE):
			r.validate_ref_link({"reference": "a", "piece": "P", "grade": "great", "judged_by": "c"})

	def test_key(self):
		self.assertEqual(r.ref_link_key({"reference": "a", "shot": "", "piece": "P"}), ("a", None, "P"))


class TestTask(unittest.TestCase):
	def test_kinds(self):
		r.validate_task({"kind": "todo"})
		for k in ("story", "tick", None):
			with self.assertRaises(VE):
				r.validate_task({"kind": k})

	def test_prep_needs_shoot(self):
		with self.assertRaises(VE):
			r.validate_task({"kind": "prep"})
		r.validate_task({"kind": "prep", "shoot": "SHOOT-1"})

	def test_done_and_skipped(self):
		with self.assertRaises(VE):
			r.validate_task({"kind": "todo", "done": 1, "skipped": 1})

	def test_tick(self):
		now = datetime(2026, 11, 25)
		self.assertEqual(r.task_tick_fields(0, "a", now, "b", now), (None, None))
		self.assertEqual(r.task_tick_fields(1, None, None, "b", now), ("b", now))


if __name__ == "__main__":
	unittest.main()
