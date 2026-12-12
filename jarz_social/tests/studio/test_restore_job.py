"""The ``restore_archived`` data job, and the generic ``changes`` list on both jobs' preview items."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.api.studio import jobs, pieces
from jarz_social.services.studio import data_jobs, data_jobs_api, paid_cycle
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape


class TestRestoreJob(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.n = 0
		p = mock.patch.object(data_jobs_api, "_now", lambda: self.site.clock)
		p.start()
		self.addCleanup(p.stop)
		s = self.site
		s.add("Studio Piece", name="PC-A1", title="Old static", format="static", stage="Approved", archived=1, use="Feed only", current_version="PC-A1-v1")
		s.add("Studio Version", name="PC-A1-v1", piece="PC-A1", version_no=1, kind="static", is_current=1, rating_open=1, hidden=0, locked=0,
			ready_for_ads=0, creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 24))  # fmt: skip
		s.add("Studio Verdict", name="VRD-A1", piece="PC-A1", version="PC-A1-v1", phase="final", verdict="RUN", sell=4, pct=80,
			stale=0, judged_on=date(2026, 11, 24), creation=datetime(2026, 11, 24, 9, 1))  # fmt: skip
		s.add("Studio Piece", name="PC-A2", title="Old reel", format="reel", stage="Approved", archived=1, use="Feed + paid")
		s.add("Studio Piece", name="PC-A3", title="Live static", format="static", stage="In review", archived=0, use="Feed only")
		s.add("Studio Piece", name="PC-A4", title="Gone", format="static", stage="Rejected", archived=1, use="Feed only")
		s.add("Studio Piece", name="PC-A5", title="Lotus cheesecake static", format="static", stage="Approved", archived=1, use="Feed only")
		s.add("Studio Piece", name="PC-A6", title="Carrot Cheesecake reveal", format="static", stage="Approved", archived=1, use="Feed only")
		s.login("bot@jarz.test", ["Studio Service"])

	def rid(self):
		self.n += 1
		return f"rst-{self.n}"

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def preview(self, rows, job="restore_archived"):
		return self.call(jobs.preview, job=job, params={"rows": rows}, request_id=self.rid())

	def apply(self, run, rows):
		return self.call(jobs.apply, job="restore_archived", params={"rows": rows}, preview_run_id=run, request_id=self.rid())

	def founder(self):
		self.site.login(USERS["abdelrahman"], ROLES["abdelrahman"])

	def piece(self, pid):
		return self.site.row("Studio Piece", pid)

	def test_registered_for_the_founder_cap_200_both_languages(self):
		job = data_jobs.REGISTRY["restore_archived"]
		self.assertEqual((job.apply_policy, job.max_items), (data_jobs.FOUNDER, 200))
		for lang in ("en", "ar"):
			self.assertTrue(data_jobs.words.say("job.restore_archived.title", lang))
			self.assertTrue(data_jobs.words.say("job.restore_archived.desc", lang))

	def test_bot_previews_but_not_permitted_to_apply_founder_applies(self):
		rows = [{"piece_id": "PC-A1", "use": "Paid only"}]
		run = self.preview(rows)
		assert_matches_shape(run, "jobs.preview")
		it = run["items"][0]
		self.assertEqual(
			(it["piece_id"], it["title"], it["format"], it["stage"], it["use_was"], it["use"], it["archived"]),
			("PC-A1", "Old static", "static", "Approved", "Feed only", "Paid only", True),
		)
		self.assertIn("thumb", it)
		self.assertIn("verdict", it)
		self.assertEqual(self.piece("PC-A1")["archived"], 1)  # a preview writes nothing
		self.assertIsNone(self.apply(run["run_id"], rows))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.founder()
		done = self.apply(run["run_id"], rows)
		assert_matches_shape(done, "jobs.apply")
		self.assertEqual(done["item_count"], 1)
		p = self.piece("PC-A1")
		self.assertEqual((p["archived"], p["use"], p["stage"]), (0, "Paid only", "Approved"))

	def test_restored_piece_is_visible_to_get_and_paid_view(self):
		rows = [{"piece_id": "PC-A1", "use": "Paid only"}, {"piece_id": "PC-A2"}]
		run = self.preview(rows)
		self.founder()
		self.apply(run["run_id"], rows)
		self.assertEqual(self.call(pieces.get, piece_id="PC-A2")["id"], "PC-A2")
		got = self.call(pieces.get, piece_id="PC-A1")
		self.assertEqual((got["id"], got["use"]), ("PC-A1", "Paid only"))
		self.assertIn("PC-A2", [(i.get("piece") or i)["id"] for i in self.call(pieces.library)["items"]])
		view = self.call(pieces.paid_view)
		self.assertEqual([i["piece"]["id"] for i in view["ready"]["items"]], ["PC-A1"])
		self.assertEqual(self.call(pieces.paid_view)["ready"]["count"], 1)

	def test_error_rows(self):
		rows = [
			{"piece_id": "PC-NOPE"},
			{"piece_id": "PC-A4"},
			{"piece_id": "PC-A5"},
			{"piece_id": "PC-A6"},
			{"piece_id": "PC-A2", "use": "Paid only"},  # a reel cannot be Paid only
			{"piece_id": "PC-A1", "use": "Nonsense"},
			{"piece_id": "PC-A1"},
		]
		run = self.preview(rows)
		errs = {e["piece_id"]: e["error"] for e in run["counts"]["error_rows"]}
		self.assertEqual(set(errs), {"PC-NOPE", "PC-A4", "PC-A5", "PC-A6", "PC-A2", "PC-A1"})
		self.assertIn("Rejected", errs["PC-A4"])
		self.assertIn("Lotus", errs["PC-A5"])
		self.assertIn("Paid only is only for", errs["PC-A2"])
		self.assertEqual((run["counts"]["errors"], run["counts"]["changed"]), (6, 1))
		self.assertEqual(run["items"][0]["piece_id"], "PC-A1")
		self.founder()
		self.apply(run["run_id"], rows)
		self.assertEqual(self.piece("PC-A5")["archived"], 1)
		self.assertEqual(self.piece("PC-A2")["archived"], 1)

	def test_not_archived_row_is_skipped_unless_use_changes(self):
		run = self.preview([{"piece_id": "PC-A3"}, {"piece_id": "PC-A3", "use": "Feed only"}])
		self.assertEqual((run["counts"]["unchanged"], run["item_count"], run["counts"]["errors"]), (1, 0, 1))
		run = self.preview([{"piece_id": "PC-A3", "use": "Feed + paid"}])
		self.assertEqual((run["counts"]["unchanged"], run["item_count"]), (0, 1))
		it = run["items"][0]
		self.assertFalse(it["archived"])
		self.assertEqual([c["field"] for c in it["changes"]], ["use"])

	def test_changes_list_on_restore_and_label_jobs(self):
		run = self.preview([{"piece_id": "PC-A1", "use": "Paid only"}])
		self.assertEqual(
			run["items"][0]["changes"],
			[
				{"field": "archived", "label": "Archived", "was": "Yes", "now": "No"},
				{"field": "use", "label": "Use", "was": "Feed only", "now": "Paid only"},
			],
		)
		angle, hook = paid_cycle.ANGLES[0], paid_cycle.HOOK_TYPES[0]
		lab = self.preview([{"piece_id": "PC-A3", "angle": angle, "hook": hook}], job="label_angle_hook")
		it = lab["items"][0]
		self.assertIn("thumb", it)
		self.assertEqual(it["angle"], angle)  # existing fields stay
		self.assertEqual(
			it["changes"],
			[
				{"field": "angle", "label": "Angle", "was": None, "now": angle},
				{"field": "hook", "label": "Hook", "was": None, "now": hook},
			],
		)


if __name__ == "__main__":
	unittest.main()
