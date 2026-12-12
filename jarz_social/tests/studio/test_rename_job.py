"""The ``rename_flavour`` data job."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest import mock

from jarz_social.api.studio import jobs
from jarz_social.services.studio import data_jobs, data_jobs_api
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape


class TestRenameJob(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.n = 0
		p = mock.patch.object(data_jobs_api, "_now", lambda: self.site.clock)
		p.start()
		self.addCleanup(p.stop)
		s = self.site
		s.add("Studio Flavour", name="lotus", flavour_id="lotus", flavour_name="Lotus Cheesecake", status="live")
		s.add("Studio Flavour", name="carrot-cake", flavour_id="carrot-cake", flavour_name="Carrot cake", status="paused")
		s.add("Studio Flavour", name="mango", flavour_id="mango", flavour_name="Mango Cheesecake", status="live")
		s.add("Studio Piece", name="PC-L1", title="Lotus Cheesecake spoon", format="static", stage="Approved", current_version="PC-L1-v1")
		s.add("Studio Version", name="PC-L1-v1", piece="PC-L1", version_no=1, kind="static", title="Lotus Cheesecake, close up", is_current=1,
			creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 24))  # fmt: skip
		s.add("Studio Version", name="PC-L1-v2", piece="PC-L1", version_no=2, kind="static", title="Lotus drizzle", is_current=0,
			creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 24))  # fmt: skip
		s.add("Studio Version", name="PC-L1-v3", piece="PC-L1", version_no=3, kind="static", title="Mango", is_current=0,
			creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 24))  # fmt: skip
		s.login("bot@jarz.test", ["Studio Service"])

	def rid(self):
		self.n += 1
		return f"rn-{self.n}"

	def preview(self, **params):
		return self.w.call(jobs.preview, job="rename_flavour", params=params, request_id=self.rid())

	def apply(self, run, **params):
		return self.w.call(jobs.apply, job="rename_flavour", params=params, preview_run_id=run, request_id=self.rid())

	def founder(self):
		self.site.login(USERS["abdelrahman"], ROLES["abdelrahman"])

	def test_registered_founder_both_languages(self):
		job = data_jobs.REGISTRY["rename_flavour"]
		self.assertEqual(job.apply_policy, data_jobs.FOUNDER)
		for lang in ("en", "ar"):
			self.assertTrue(data_jobs.words.say("job.rename_flavour.title", lang))
			self.assertTrue(data_jobs.words.say("job.rename_flavour.desc", lang))

	def test_preview_lists_mentions_writes_nothing_bot_cannot_apply(self):
		kw = dict(flavour_id="lotus", new_name="Speculoos Cheesecake", replace_titles=True)
		run = self.preview(**kw)
		assert_matches_shape(run, "jobs.preview")
		by_id = {i["id"]: i for i in run["items"]}
		self.assertEqual(by_id["lotus"]["changes"], [{"field": "flavour_name", "label": "Name", "was": "Lotus Cheesecake", "now": "Speculoos Cheesecake"}])
		self.assertEqual(by_id["PC-L1-v1"]["changes"][0]["now"], "Speculoos Cheesecake, close up")
		self.assertEqual(by_id["PC-L1-v2"]["changes"][0]["now"], "Speculoos drizzle")
		self.assertNotIn("PC-L1-v3", by_id)
		self.assertEqual(by_id["PC-L1"]["kind"], "piece_title")
		self.assertEqual(by_id["PC-L1"]["changes"], [])
		self.assertIn("thumb", by_id["PC-L1-v1"])
		self.assertEqual(self.site.row("Studio Flavour", "lotus")["flavour_name"], "Lotus Cheesecake")
		self.assertIsNone(self.apply(run["run_id"], **kw))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_founder_apply_renames_keeps_id_and_replaces_titles(self):
		kw = dict(flavour_id="lotus", new_name="Speculoos Cheesecake", replace_titles=True)
		before = len(list(self.site.rows("Studio Flavour")))
		run = self.preview(**kw)
		self.founder()
		done = self.apply(run["run_id"], **kw)
		assert_matches_shape(done, "jobs.apply")
		self.assertEqual(done["item_count"], 3)
		self.assertEqual(self.site.row("Studio Flavour", "lotus")["flavour_name"], "Speculoos Cheesecake")
		self.assertEqual(self.site.row("Studio Version", "PC-L1-v1")["title"], "Speculoos Cheesecake, close up")
		self.assertEqual(self.site.row("Studio Version", "PC-L1-v2")["title"], "Speculoos drizzle")
		self.assertEqual(self.site.row("Studio Piece", "PC-L1")["title"], "Lotus Cheesecake spoon")  # mention only
		self.assertEqual(len(list(self.site.rows("Studio Flavour"))), before)

	def test_without_replace_titles_only_the_flavour_changes(self):
		kw = dict(flavour_id="carrot-cake", new_name="Carrot Cheesecake")
		run = self.preview(**kw)
		self.founder()
		self.assertEqual(self.apply(run["run_id"], **kw)["item_count"], 1)
		self.assertEqual(self.site.row("Studio Flavour", "carrot-cake")["flavour_name"], "Carrot Cheesecake")

	def test_errors(self):
		for kw, code in (
			(dict(flavour_id="nope", new_name="X"), "NOT_FOUND"),
			(dict(flavour_id="lotus", new_name="Lotus Deluxe"), "VALIDATION"),
			(dict(flavour_id="lotus", new_name="mango cheesecake"), "VALIDATION"),
			(dict(flavour_id="lotus", new_name="Lotus Cheesecake"), "VALIDATION"),
			(dict(flavour_id="lotus", new_name="  "), "VALIDATION"),
			(dict(flavour_id="lotus"), "VALIDATION"),
		):
			self.assertIsNone(self.preview(**kw), kw)
			assert_error_envelope(self.site.error, code)


if __name__ == "__main__":
	unittest.main()
