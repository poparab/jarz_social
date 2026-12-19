"""completeness_check: the daily list of live pieces that lack what their stage requires. Writes signals, runs in Shadow."""

from __future__ import annotations

import unittest
from datetime import date, timedelta

from jarz_social.services.studio import requirements
from jarz_social.services.studio.jobs import base, completeness_check
from jarz_social.tests.studio.jobs._world import NOW, World

TODAY = date(2026, 12, 20)


def piece(name, stage="Script", **kw):
	return {
		"name": name, "title": f"Piece {name}", "stage": stage, "format": "reel", "use": "Feed only", "persona": "Household",
		"situation": "Jars for the house", "layer": "Hub", "level": 3, "flavours": ["mango-cheesecake"], "title_ar": "ملعقة",
		"script_opening": "Hi", "assignee_name": None, **kw,
	}  # fmt: skip


def row(field, stage="Script", mode="Block", **kw):
	return {"stage": stage, "format": None, "use": None, "field": field, "mode": mode, "valid_from": date(2026, 12, 19), "archived": 0, **kw}


class TestDecide(unittest.TestCase):
	def keys(self, pieces, rows, **kw):
		return [r["key"] for r in completeness_check.decide(pieces, rows, TODAY, **kw)]

	def test_a_complete_world_writes_nothing(self):
		self.assertEqual(self.keys([piece("PC-1"), piece("PC-2", "In review")], list(requirements.DEFAULT_ROWS)), [])

	def test_one_total_and_one_row_per_piece_at_review_approved_scheduled_only(self):
		rows = [row("title_ar", "Idea"), row("persona", "Script", "Warn")]
		pieces = [
			piece("PC-1", "Script", title_ar=None), piece("PC-2", "In review", title_ar=" "), piece("PC-3", "Approved", persona=None),
			piece("PC-4", "Scheduled", title_ar=None), piece("PC-5", "Posted", title_ar=None), piece("PC-6", "Idea", title_ar=None),
		]  # fmt: skip
		out = completeness_check.decide(pieces, rows, TODAY)
		self.assertEqual([r["key"] for r in out], ["completeness:total", "completeness:PC-2", "completeness:PC-3", "completeness:PC-4"])
		total = out[0]
		self.assertEqual(total["ids"], {"count": 6})
		self.assertIn("6 pieces miss required data", total["text"])
		self.assertIn("Arabic title 5", total["text"])  # Warn rows count too
		self.assertIn("Persona 1", total["text"])
		self.assertEqual({r["level"] for r in out}, {"warn"})
		self.assertEqual(out[1]["ids"], {"piece": "PC-2"})
		self.assertIn("In review", out[1]["text"])

	def test_parked_archived_and_rejected_pieces_are_left_out_and_owner_defaults_to_ali(self):
		pieces = [
			piece("PC-1", "Approved", title_ar=None, parked="waits"), piece("PC-2", "Approved", title_ar=None, archived=1),
			piece("PC-3", "Rejected", title_ar=None), piece("PC-4", "Approved", title_ar=None, assignee_name="Noor"),
			piece("PC-5", "Approved", title_ar=None),
		]  # fmt: skip
		out = completeness_check.decide(pieces, [row("title_ar", "Idea")], TODAY)
		self.assertEqual([(r["key"], r["owner"]) for r in out], [("completeness:total", "Ali"), ("completeness:PC-4", "Noor"), ("completeness:PC-5", "Ali")])

	def test_delayed_launch_titles_get_one_advice_signal_and_no_other_effect(self):
		pieces = [piece("PC-1", "Approved", title="Carrot tease"), piece("PC-2", "Script", title_ar="كاروت"), piece("PC-3", "Posted", title="Mango"), piece("PC-4", "Script", title="Lotus", archived=1)]
		out = completeness_check.decide(pieces, [], TODAY)
		self.assertEqual([(r["key"], r["level"], r["ids"]) for r in out], [("completeness:delayed-titles", "warn", {"count": 2})])

	def test_a_caption_row_reads_the_posts_when_they_are_given(self):
		rows = [row("caption", "In review")]
		p = piece("PC-1", "In review")
		self.assertEqual(self.keys([p], rows), [])  # posts unknown
		self.assertEqual(self.keys([p], rows, posts={"PC-1": []}), ["completeness:total", "completeness:PC-1"])
		live = {"PC-1": [{"status": "Draft", "slot_time": "2026-12-22 10:00:00", "studio_channel": "Feed reel", "caption": "x"}]}
		self.assertEqual(self.keys([p], rows, posts=live), [])

	def test_the_seed_rows_stand_in_when_there_are_no_rows(self):
		self.assertEqual(self.keys([piece("PC-1", "Approved", persona=None)], None), ["completeness:total", "completeness:PC-1"])


class TestRunner(World):
	def add_piece(self, name, stage, **kw):
		d = {"name": name, "title": f"Piece {name}", "stage": stage, "format": "reel", "use": "Feed only", "persona": "Household",
			"situation": "Jars for the house", "layer": "Hub", "level": 3, "title_ar": "ملعقة", "archived": 0, "parked": None}  # fmt: skip
		d.update(kw)
		self.site.add("Studio Piece", **d)
		self.site.add("Studio Piece Flavour", parent=name, parenttype="Studio Piece", idx=1, flavour="mango-cheesecake")

	def setUp(self):
		super().setUp()
		requirements.clear_cache()
		self.addCleanup(requirements.clear_cache)
		self.site.add("Studio Requirement", name="REQ-1", stage="Idea", format=None, use=None, field="title_ar", mode="Block", valid_from=date(2026, 11, 1), note=None, archived=0)

	def test_it_runs_in_shadow_writes_the_day_and_resolves_what_got_fixed(self):
		self.shadow()
		self.add_piece("PC-1", "In review", title_ar=None, assignee="noor")
		self.add_piece("PC-2", "Script", title_ar=None)
		self.add_piece("PC-3", "Approved")
		out = completeness_check.run(NOW)
		self.assertEqual((out["status"], out["counts"]["checked"], out["counts"]["flagged"]), ("ok", 3, 1))
		rows = self.signals("jobs-completeness", resolved=False)
		self.assertEqual(sorted(r["signal_key"] for r in rows), ["completeness:PC-1", "completeness:total"])
		self.assertEqual([r["owner_name"] for r in rows if r["signal_key"] == "completeness:PC-1"], ["Noor"])
		self.site.set_value("Studio Piece", "PC-1", "title_ar", "ملعقة")
		self.site.set_value("Studio Piece", "PC-2", "title_ar", "ملعقة")
		requirements.clear_cache()
		completeness_check.run(NOW + timedelta(hours=1))
		self.assertEqual(self.signals("jobs-completeness", resolved=False), [])
		self.assertEqual(self.notes(), [])

	def test_a_locked_job_does_nothing_and_the_spec_matches_hooks(self):
		base.acquire_lock("completeness_check", 600)
		self.assertEqual(completeness_check.run(NOW)["status"], "locked")
		self.assertEqual((completeness_check.SPEC.cron, completeness_check.SPEC.shadow_ok), ("50 7 * * *", True))


if __name__ == "__main__":
	unittest.main()
