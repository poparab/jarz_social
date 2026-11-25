"""The plan CLI: runs without Frappe, prints the plan, compares stages with the recorded old answers."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

from jarz_social.migrate import import_sqlite, plan_cli
from jarz_social.migrate.common import Ref
from jarz_social.tests.studio.migrate._export import PREFIX, Synth

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))


def write_golden(base: str, pieces: dict) -> str:
	d = os.path.join(base, "golden", "pieces")
	os.makedirs(d, exist_ok=True)
	for pid, (stage, extra) in pieces.items():
		with open(os.path.join(d, pid + ".json"), "w", encoding="utf-8") as fh:
			json.dump({"piece": {"id": pid, "stage": stage, **extra}}, fh)
	return os.path.join(base, "golden")


class TestPlan(unittest.TestCase):
	def setUp(self):
		self.ex = Synth(self)

	def plan(self, golden=None):
		return plan_cli.plan(self.ex.dir, golden, PREFIX)

	def test_plan_numbers(self):
		p = self.plan()
		self.assertEqual(p["documents"]["Studio Rating"], 3)
		self.assertEqual(p["rating_checksum_source"]["count"], 6)
		self.assertEqual((p["rating_checksum_plan"]["count"], p["rating_checksum_plan"]["sum"]), (3, 12))
		self.assertEqual(p["media"]["review_server"], p["media"]["copy_manifest"])
		self.assertEqual(p["problems"]["vote_person_missing"]["examples"], ["votes:i3::nobody"])
		self.assertTrue(p["problems"]["media_shared"]["info"])
		self.assertIn("st_history", plan_cli.transform.NOT_IMPORTED)

	def test_stage_agreement_and_disagreement(self):
		g = write_golden(self.ex.dir, {"cx-1": ("Idea", {"script_lines": [], "flavours": [], "versions": []}), "cx-2": ("Scheduled", {"script_lines": [1], "flavours": [1], "versions": [1, 2]})})
		p = self.plan(g)["golden"]
		self.assertEqual((p["golden_pieces"], p["stage_agree"]), (2, 1))
		self.assertEqual(p["stage_differ"], [("cx-2", "Scheduled", "In review")])
		self.assertEqual(p["extra_differ"]["script_lines"], [("cx-2", 1, 2)])
		self.assertNotIn("flavours", p["extra_differ"])  # one real flavour, one missing flavour dropped: 1 and 1
		self.assertNotIn("versions", p["extra_differ"])

	def test_a_piece_missing_from_the_plan_is_reported(self):
		g = write_golden(self.ex.dir, {"cx-404": ("Idea", {})})
		self.assertEqual(self.plan(g)["golden"]["missing_in_plan"], ["cx-404"])

	def test_render_and_main(self):
		buf = io.StringIO()
		with redirect_stdout(buf):
			rc = plan_cli.main([self.ex.dir, "--legacy-media-prefix", PREFIX])
		out = buf.getvalue()
		self.assertEqual(rc, 0)
		for needle in ("Documents per DocType", "Problems by code", "Rating checksum", "Stage agreement", "Tables not imported"):
			self.assertIn(needle, out)

	def test_json_output(self):
		buf = io.StringIO()
		with redirect_stdout(buf):
			plan_cli.main([self.ex.dir, "--json"])
		self.assertIn("Studio Piece", json.loads(buf.getvalue())["documents"])

	def test_a_bad_prefix_is_refused(self):
		self.assertEqual(plan_cli.main([self.ex.dir, "--legacy-media-prefix", "nope"]), 2)

	def test_runs_without_frappe(self):
		code = "import sys; sys.modules['frappe'] = None; import jarz_social.migrate.plan_cli, jarz_social.migrate.transform; print('ok')"
		out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
		self.assertEqual(out.stdout.strip(), "ok", out.stderr)


class TestOrdering(unittest.TestCase):
	def doc(self, i, parent=None):
		return {"doctype": "Studio Moment", "legacy_id": i, "parent_moment": Ref("Studio Moment", parent) if parent else None}

	def test_parents_come_first(self):
		out = import_sqlite.order_self_refs([self.doc("c", "b"), self.doc("b", "a"), self.doc("a")])
		self.assertEqual([d["legacy_id"] for d in out], ["a", "b", "c"])

	def test_a_cycle_is_broken_not_looped(self):
		out = import_sqlite.order_self_refs([self.doc("a", "b"), self.doc("b", "a")])
		self.assertEqual(len(out), 2)
		self.assertTrue(any(d["parent_moment"] is None for d in out))


class TestCompare(unittest.TestCase):
	def test_same(self):
		import datetime as dt

		s = import_sqlite.same
		self.assertTrue(s(None, ""))
		self.assertTrue(s(0, None))
		self.assertTrue(s(dt.date(2026, 11, 1), "2026-11-01"))
		self.assertTrue(s(dt.datetime(2026, 11, 1, 10, 0, 0, 5), "2026-11-01 10:00:00"))
		self.assertTrue(s(dt.timedelta(hours=9, minutes=5), "09:05:00"))
		self.assertTrue(s(1.0, 1))
		self.assertFalse(s("a", "b"))
		self.assertFalse(s(1, 2))
		self.assertFalse(s("x", None))


if __name__ == "__main__":
	unittest.main()
