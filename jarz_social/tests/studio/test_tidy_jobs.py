"""The ``retire_versions`` and ``archive_pieces`` data jobs."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest import mock

from jarz_social.api.studio import jobs, pieces
from jarz_social.services.studio import data_jobs, data_jobs_api
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape


def _v(s, name, piece, no, **kw):
	s.add("Studio Version", name=name, piece=piece, version_no=no, kind="static", is_current=0, rating_open=1, hidden=0, locked=0,
		creation=datetime(2026, 11, 22, 1, no), modified=datetime(2026, 11, 24), **kw)  # fmt: skip


class TestTidyJobs(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.n = 0
		p = mock.patch.object(data_jobs_api, "_now", lambda: self.site.clock)
		p.start()
		self.addCleanup(p.stop)
		s = self.site
		s.add("Studio Piece", name="PC-T1", title="Three versions", format="static", stage="In review", archived=0, current_version="PC-T1-v4")
		for no in (1, 2, 3, 4):
			_v(s, f"PC-T1-v{no}", "PC-T1", no)
		s.add("Studio Piece", name="PC-T2", title="One version", format="static", stage="In review", archived=0, current_version="PC-T2-v1")
		_v(s, "PC-T2-v1", "PC-T2", 1)
		s.add("Studio Piece", name="PC-S1", title="Stories, evening: Tonight's order", format="carousel", stage="Posted", archived=0)
		s.add("Studio Piece", name="PC-S2", title="Stories, afternoon", format="reel", stage="Posted", archived=0)
		s.add("Studio Piece", name="PC-S3", title="Already away", format="reel", stage="Posted", archived=1)
		s.add("Studio Piece", name="PC-S4", title="Has a post", format="reel", stage="Scheduled", archived=0)
		s.add("Social Post", name="SP-1", studio_piece="PC-S4", status="Scheduled")
		s.add("Studio Piece", name="PC-S5", title="Has an ad", format="reel", stage="Posted", archived=0)
		s.add("Studio Ad", name="AD-1", piece="PC-S5", state="Live", archived=0)
		s.login("bot@jarz.test", ["Studio Service"])

	def rid(self):
		self.n += 1
		return f"td-{self.n}"

	def preview(self, job, **params):
		return self.w.call(jobs.preview, job=job, params=params, request_id=self.rid())

	def apply(self, job, run, **params):
		return self.w.call(jobs.apply, job=job, params=params, preview_run_id=run, request_id=self.rid())

	def founder(self):
		self.site.login(USERS["abdelrahman"], ROLES["abdelrahman"])

	def row(self, dt, name):
		return self.site.row(dt, name)

	def test_registered_founder_both_languages(self):
		for key, cap in (("retire_versions", 200), ("archive_pieces", 200)):
			job = data_jobs.REGISTRY[key]
			self.assertEqual((job.apply_policy, job.max_items), (data_jobs.FOUNDER, cap))
			for lang in ("en", "ar"):
				self.assertTrue(data_jobs.words.say(f"job.{key}.title", lang))
				self.assertTrue(data_jobs.words.say(f"job.{key}.desc", lang))

	def test_retire_preview_bot_cannot_apply_founder_retires(self):
		kw = dict(version_ids=["PC-T1-v3"], reason="Stray 2-file version")
		run = self.preview("retire_versions", **kw)
		assert_matches_shape(run, "jobs.preview")
		it = run["items"][0]
		self.assertEqual((it["id"], it["piece_id"], it["changes"][0]["now"], it["changes"][1]["now"]), ("PC-T1-v3", "PC-T1", "Yes", "Retired: Stray 2-file version"))
		self.assertIn("thumb", it)
		self.assertEqual(self.row("Studio Version", "PC-T1-v3")["hidden"], 0)  # a preview writes nothing
		self.assertIsNone(self.apply("retire_versions", run["run_id"], **kw))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.founder()
		done = self.apply("retire_versions", run["run_id"], **kw)
		assert_matches_shape(done, "jobs.apply")
		v = self.row("Studio Version", "PC-T1-v3")
		self.assertEqual((v["hidden"], v["tags"]), (1, "Retired: Stray 2-file version"))
		self.assertEqual(self.row("Studio Piece", "PC-T1")["current_version"], "PC-T1-v4")
		listed = [x["id"] for x in self.w.call(pieces.get, piece_id="PC-T1")["versions"]]
		self.assertNotIn("PC-T1-v3", listed)
		self.assertIn("PC-T1-v4", listed)
		self.assertEqual(self.row("Studio Version", "PC-T1-v3")["name"], "PC-T1-v3")  # never deleted

	def test_retiring_the_newest_moves_current_back(self):
		kw = dict(version_ids=["PC-T1-v4"])
		run = self.preview("retire_versions", **kw)
		self.founder()
		self.apply("retire_versions", run["run_id"], **kw)
		self.assertEqual(self.row("Studio Piece", "PC-T1")["current_version"], "PC-T1-v3")

	def test_retire_error_rows_and_skip(self):
		run = self.preview("retire_versions", version_ids=["PC-NOPE-v1", "PC-T2-v1", "PC-T1-v1", "PC-T1-v1"])
		errs = {e["version_id"]: e["error"] for e in run["counts"]["error_rows"]}
		self.assertEqual(set(errs), {"PC-NOPE-v1", "PC-T2-v1", "PC-T1-v1"})
		self.assertIn("last live", errs["PC-T2-v1"])
		self.assertEqual(run["counts"]["errors"], 3)  # the duplicate counts too
		self.assertEqual(run["item_count"], 1)
		self.founder()
		self.apply("retire_versions", run["run_id"], version_ids=["PC-NOPE-v1", "PC-T2-v1", "PC-T1-v1", "PC-T1-v1"])
		again = self.preview("retire_versions", version_ids=["PC-T1-v1"])
		self.assertEqual((again["counts"]["unchanged"], again["item_count"]), (1, 0))

	def test_archive_preview_apply_and_stage_kept(self):
		kw = dict(piece_ids=["PC-S1", "PC-S2"], reason="Legacy story days")
		run = self.preview("archive_pieces", **kw)
		assert_matches_shape(run, "jobs.preview")
		self.assertEqual([i["id"] for i in run["items"]], ["PC-S1", "PC-S2"])
		self.assertEqual(run["items"][0]["changes"], [{"field": "archived", "label": "Archived", "was": "No", "now": "Yes"}])
		self.assertIn("thumb", run["items"][0])
		self.assertEqual(self.row("Studio Piece", "PC-S1")["archived"], 0)
		self.assertIsNone(self.apply("archive_pieces", run["run_id"], **kw))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.founder()
		done = self.apply("archive_pieces", run["run_id"], **kw)
		assert_matches_shape(done, "jobs.apply")
		self.assertEqual(done["item_count"], 2)
		p = self.row("Studio Piece", "PC-S1")
		self.assertEqual((p["archived"], p["stage"]), (1, "Posted"))

	def test_archive_error_rows(self):
		run = self.preview("archive_pieces", piece_ids=["PC-NOPE", "PC-S3", "PC-S4", "PC-S5", "PC-S1", "PC-S1"], reason="x")
		errs = {e["piece_id"]: e["error"] for e in run["counts"]["error_rows"]}
		self.assertEqual(set(errs), {"PC-NOPE", "PC-S4", "PC-S5", "PC-S1"})
		self.assertIn("unpublished post", errs["PC-S4"])
		self.assertIn("live ad", errs["PC-S5"])
		self.assertEqual((run["counts"]["unchanged"], run["item_count"]), (1, 1))

	def test_archive_needs_a_reason(self):
		self.assertIsNone(self.preview("archive_pieces", piece_ids=["PC-S1"]))
		assert_error_envelope(self.site.error, "VALIDATION")


if __name__ == "__main__":
	unittest.main()
