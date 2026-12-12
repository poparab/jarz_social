"""The ``label_angle_hook`` data job: preview, the founder-only apply, the vocabulary, skips, the cap, and a run that carries its params."""

from __future__ import annotations

import unittest
from datetime import timedelta
from unittest import mock

from jarz_social.api.studio import jobs, pieces
from jarz_social.services.studio import data_jobs, data_jobs_api, paid_cycle
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

ANGLE, ANGLE2 = paid_cycle.ANGLES[0], paid_cycle.ANGLES[1]
HOOK = paid_cycle.HOOK_TYPES[0]


class TestLabelJob(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.n = 0
		p = mock.patch.object(data_jobs_api, "_now", lambda: self.site.clock)
		p.start()
		self.addCleanup(p.stop)
		self.site.login("bot@jarz.test", ["Studio Service"])

	def rid(self):
		self.n += 1
		return f"lbl-{self.n}"

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def preview(self, rows):
		return self.call(jobs.preview, job="label_angle_hook", params={"rows": rows}, request_id=self.rid())

	def apply(self, run, rows):
		return self.call(jobs.apply, job="label_angle_hook", params={"rows": rows}, preview_run_id=run, request_id=self.rid())

	def founder(self):
		self.site.login(USERS["abdelrahman"], ROLES["abdelrahman"])

	def piece(self, pid):
		return self.site.row("Studio Piece", pid)

	def test_registered_for_the_founder_with_a_cap_of_200_and_both_languages(self):
		job = data_jobs.REGISTRY["label_angle_hook"]
		self.assertEqual((job.apply_policy, job.max_items), (data_jobs.FOUNDER, 200))
		self.assertEqual(job.params["rows"]["type"], "list")
		for lang in ("en", "ar"):
			self.assertTrue(data_jobs.words.say("job.label_angle_hook.title", lang))
			self.assertTrue(data_jobs.words.say("job.label_angle_hook.desc", lang))

	def test_the_bot_previews_but_cannot_apply_and_the_founder_can(self):
		rows = [{"piece_id": "PC-00163", "angle": ANGLE, "hook": HOOK, "evidence": "first line is the price"}]
		run = self.preview(rows)
		assert_matches_shape(run, "jobs.preview")
		self.assertEqual(run["item_count"], 1)
		self.assertEqual(
			run["items"][0],
			{
				"id": "PC-00163", "piece_id": "PC-00163", "title": "#3 Thank you, me", "angle_was": None, "hook_was": None,
				"angle": ANGLE, "hook": HOOK, "evidence": "first line is the price", "thumb": "https://cdn.example.test/review/MED-000000170/thumb.jpg",
				"changes": [
					{"field": "angle", "label": "Angle", "was": None, "now": ANGLE},
					{"field": "hook", "label": "Hook", "was": None, "now": HOOK},
				],
			},
		)  # fmt: skip
		self.assertFalse(self.piece("PC-00163").get("angle"))  # a preview writes nothing
		self.assertIsNone(self.apply(run["run_id"], rows))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.founder()
		done = self.apply(run["run_id"], rows)
		assert_matches_shape(done, "jobs.apply")
		self.assertEqual((done["mode"], done["item_count"], done["preview_run"]), ("Apply", 1, run["run_id"]))
		self.assertEqual((self.piece("PC-00163")["angle"], self.piece("PC-00163")["hook"]), (ANGLE, HOOK))

	def test_apply_goes_through_pieces_update(self):
		rows = [{"piece_id": "PC-00163", "angle": ANGLE}]
		run = self.preview(rows)
		self.founder()
		from jarz_social.services.studio import pieces_api

		with mock.patch.object(pieces_api, "update", wraps=pieces_api.update) as upd:
			self.apply(run["run_id"], rows)
		upd.assert_called_once_with("PC-00163", {"angle": ANGLE})

	def test_a_value_outside_the_vocabulary_is_an_error_and_not_applied(self):
		rows = [
			{"piece_id": "PC-00163", "angle": "Made up angle", "hook": HOOK},
			{"piece_id": "PC-00188", "hook": "Not a hook"},
			{"piece_id": "PC-00001", "angle": ANGLE},
			{"piece_id": "PC-99999", "angle": ANGLE},
		]
		run = self.preview(rows)
		self.assertEqual((run["counts"]["errors"], run["counts"]["changed"], run["item_count"]), (3, 1, 1))
		self.assertEqual([e["piece_id"] for e in run["counts"]["error_rows"]], ["PC-00163", "PC-00188", "PC-99999"])
		self.assertIn("angle must be one of", run["counts"]["error_rows"][0]["error"])
		self.founder()
		done = self.apply(run["run_id"], rows)
		self.assertEqual(done["counts"]["errors"], 3)
		self.assertFalse(self.piece("PC-00163").get("angle"))
		self.assertFalse(self.piece("PC-00188").get("hook"))
		self.assertEqual(self.piece("PC-00001")["angle"], ANGLE)

	def test_unchanged_rows_are_skipped_and_counted(self):
		self.piece("PC-00163")["angle"] = ANGLE
		self.piece("PC-00163")["hook"] = HOOK
		rows = [{"piece_id": "PC-00163", "angle": ANGLE, "hook": HOOK}, {"piece_id": "PC-00001", "angle": ANGLE2}]
		run = self.preview(rows)
		self.assertEqual((run["counts"]["unchanged"], run["counts"]["changed"], run["item_count"]), (1, 1, 1))
		self.assertEqual(run["items"][0]["piece_id"], "PC-00001")

	def test_a_row_leaving_a_label_out_keeps_it(self):
		self.piece("PC-00163")["hook"] = HOOK
		run = self.preview([{"piece_id": "PC-00163", "angle": ANGLE}])
		self.assertEqual((run["items"][0]["angle"], run["items"][0]["hook"], run["items"][0]["hook_was"]), (ANGLE, HOOK, HOOK))

	def test_a_rejected_piece_and_a_repeated_piece_are_errors(self):
		self.piece("PC-00001")["stage"] = "Rejected"
		run = self.preview(
			[{"piece_id": "PC-00001", "angle": ANGLE}, {"piece_id": "PC-00163", "angle": ANGLE}, {"piece_id": "PC-00163", "angle": ANGLE2}]
		)
		self.assertEqual((run["counts"]["errors"], run["item_count"]), (2, 1))
		self.assertEqual(run["items"][0]["angle"], ANGLE)

	def test_more_than_the_cap_is_previewed_but_refused_at_apply(self):
		for i in range(201):
			self.site.add("Studio Piece", name=f"PC-5{i:04d}", title=f"Bulk {i}", format="reel", stage="Idea", archived=0)
		rows = [{"piece_id": f"PC-5{i:04d}", "angle": ANGLE} for i in range(201)]
		run = self.preview(rows)
		self.assertEqual((run["item_count"], run["truncated"], len(run["items"])), (201, True, 200))
		self.founder()
		self.assertIsNone(self.apply(run["run_id"], rows))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertFalse(self.piece("PC-50000").get("angle"))

	def test_rows_must_be_a_list(self):
		self.assertIsNone(self.call(jobs.preview, job="label_angle_hook", params={}, request_id=self.rid()))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertIsNone(self.call(jobs.preview, job="label_angle_hook", params={"rows": "nope"}, request_id=self.rid()))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_a_preview_run_carries_what_an_app_needs_to_apply_it(self):
		rows = [{"piece_id": "PC-00163", "angle": ANGLE, "hook": HOOK}]
		made = self.preview(rows)
		self.founder()
		page = self.call(jobs.runs, job="label_angle_hook", mode="Preview")
		assert_matches_shape(page, "jobs.runs")
		run = page["items"][0]
		self.assertEqual(
			(run["run_id"], run["job"], run["params"], run["item_count"], run["apply_policy"], run["expired"]),
			(made["run_id"], "label_angle_hook", {"rows": rows}, 1, "founder", False),
		)
		self.assertEqual(run["items"][0]["piece_id"], "PC-00163")
		self.assertTrue(run["valid_until"])
		# the app applies it with the run's own params
		done = self.call(jobs.apply, job=run["job"], params=run["params"], preview_run_id=run["run_id"], request_id=self.rid())
		self.assertEqual(done["item_count"], 1)

	def test_runs_can_fetch_one_run_and_marks_an_old_preview_expired(self):
		made = self.preview([{"piece_id": "PC-00163", "angle": ANGLE}])
		self.preview([{"piece_id": "PC-00001", "angle": ANGLE}])
		one = self.call(jobs.runs, run_id=made["run_id"])
		self.assertEqual([r["run_id"] for r in one["items"]], [made["run_id"]])
		self.site.clock = self.site.clock + timedelta(hours=3)
		self.assertTrue(self.call(jobs.runs, run_id=made["run_id"])["items"][0]["expired"])
