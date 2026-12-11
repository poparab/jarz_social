"""The jobs API: registry, preview, apply policy, scope, idempotency, roles, the run log."""

from __future__ import annotations

import json
import unittest
from datetime import timedelta
from unittest import mock

from jarz_social.api.studio import jobs as api
from jarz_social.services.studio import data_jobs, data_jobs_api, words
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

F, L, C, V = "Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Service"


class FakeJob:
	"""A job over a list of ids: apply 'fixes' them (removes them from the list)."""

	def __init__(self, ids):
		self.ids = list(ids)
		self.calls = []
		self.fail = False

	def __call__(self, dry_run, **params):
		self.calls.append((dry_run, params))
		if self.fail and not dry_run:
			raise RuntimeError("boom")
		found = list(self.ids)
		if not dry_run:
			self.ids = []
		return {"counts": {"found": len(found)}, "items": [{"id": i} for i in found]}


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self).login("bot@x.test", [V])
		self.fake = FakeJob(["PC-1", "PC-2"])
		self.founder_fake = FakeJob(["PC-9"])
		patcher = mock.patch.dict(data_jobs.REGISTRY, clear=False)
		patcher.start()
		self.addCleanup(patcher.stop)
		data_jobs.register("fake_job", self.fake, data_jobs.BOT_AFTER_PREVIEW, 5, {"mode": {"type": "str", "choices": ["a", "b"]}})
		data_jobs.register("founder_job", self.founder_fake, data_jobs.FOUNDER, 5)
		from jarz_social.services.studio.words import ar, en

		for table in (en.TEXT, ar.TEXT):
			p = mock.patch.dict(table, {f"job.{k}.{part}": f"{k} {part}" for k in ("fake_job", "founder_job") for part in ("title", "desc")})
			p.start()
			self.addCleanup(p.stop)
		self.now = self.site.clock
		patcher = mock.patch.object(data_jobs_api, "_now", lambda: self.now)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.n = 0

	def rid(self):
		self.n += 1
		return f"req-{self.n}"

	def preview(self, job="fake_job", params=None, request_id=None):
		return api.preview(job=job, params=params or {}, request_id=request_id or self.rid())

	def apply(self, run, job="fake_job", params=None, request_id=None):
		return api.apply(job=job, params=params or {}, preview_run_id=run, request_id=request_id or self.rid())

	def runs(self):
		return self.site.tables.get("Studio Job Run", [])


class TestRegistry(Base):
	def test_register_refuses_a_bad_policy_cap_or_param_type(self):
		with self.assertRaises(ValueError):
			data_jobs.register("x", self.fake, "anyone", 5)
		with self.assertRaises(ValueError):
			data_jobs.register("x", self.fake, data_jobs.FOUNDER, 0)
		with self.assertRaises(ValueError):
			data_jobs.register("x", self.fake, data_jobs.FOUNDER, data_jobs.MAX_ITEMS_CEILING + 1)
		with self.assertRaises(ValueError):
			data_jobs.register("x", self.fake, data_jobs.FOUNDER, 5, {"p": {"type": "blob"}})

	def test_paid_only_restage_is_registered_for_the_bot(self):
		job = data_jobs.REGISTRY["paid_only_restage"]
		self.assertEqual((job.apply_policy, job.params), (data_jobs.BOT_AFTER_PREVIEW, {}))

	def test_every_registered_job_has_a_title_and_description_in_both_languages(self):
		for key in data_jobs.REGISTRY:
			if key in ("fake_job", "founder_job"):
				continue
			for lang in ("en", "ar"):
				for part in ("title", "desc"):
					self.assertTrue(words.say(f"job.{key}.{part}", lang), (key, lang, part))

	def test_paid_only_restage_wraps_the_nudge_and_passes_dry_run(self):
		from jarz_social.services.studio import paid_only_restage

		with mock.patch.object(paid_only_restage, "run", return_value={"checked": 4, "moved": ["PC-1", "PC-2"], "dry_run": 1}) as run:
			out = data_jobs.REGISTRY["paid_only_restage"].fn(True)
		run.assert_called_once_with(dry_run=1)
		self.assertEqual(out, {"counts": {"checked": 4, "moved": 2}, "items": [{"id": "PC-1", "to": "In review"}, {"id": "PC-2", "to": "In review"}]})

	def test_params_are_typed_and_unknown_ones_refused(self):
		job = data_jobs.get("fake_job")
		self.assertEqual(data_jobs.clean_params(job, {"mode": "a"}), {"mode": "a"})
		self.assertEqual(data_jobs.clean_params(job, None), {})
		for bad in ({"mode": "z"}, {"other": 1}, "[1]"):
			with self.assertRaises(Exception):
				data_jobs.clean_params(job, bad)


class TestRoles(Base):
	def test_list_is_open_to_f_l_v_and_refuses_a_creator(self):
		for user, roles in (("f@x.test", [F]), ("l@x.test", [L]), ("bot@x.test", [V])):
			self.site.login(user, roles)
			out = api.list()
			assert_matches_shape(out, "jobs.list")
			self.assertIn("paid_only_restage", [j["key"] for j in out])
		self.site.login("c@x.test", [C])
		self.site.response.clear()
		self.assertIsNone(api.list())
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_preview_is_open_to_f_l_v_not_creator(self):
		for user, roles in (("f@x.test", [F]), ("l@x.test", [L]), ("bot@x.test", [V])):
			self.site.login(user, roles)
			self.assertEqual(self.preview()["mode"], "Preview")
		self.site.login("c@x.test", [C])
		self.assertIsNone(self.preview())
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_apply_refuses_a_lead_and_a_creator(self):
		run = self.preview()["run_id"]
		for user, roles in (("l@x.test", [L]), ("c@x.test", [C])):
			self.site.login(user, roles)
			self.site.response.clear()
			self.assertIsNone(self.apply(run))
			assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.assertEqual(self.fake.calls, [(True, {})])

	def test_runs_is_open_to_f_l_v_not_creator(self):
		self.preview()
		for user, roles in (("f@x.test", [F]), ("l@x.test", [L]), ("bot@x.test", [V])):
			self.site.login(user, roles)
			assert_matches_shape(api.runs(), "jobs.runs")
		self.site.login("c@x.test", [C])
		self.site.response.clear()
		self.assertIsNone(api.runs())
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_shadow_mode_refuses_preview_and_apply(self):
		self.site.login("bot@x.test", [V], "Shadow")
		self.assertIsNone(self.preview())
		assert_error_envelope(self.site.error, "SHADOW_MODE")
		self.assertEqual(self.runs(), [])


class TestPolicy(Base):
	def test_bot_applies_a_bot_after_preview_job(self):
		run = self.preview()
		assert_matches_shape(run, "jobs.preview")
		done = self.apply(run["run_id"])
		assert_matches_shape(done, "jobs.apply")
		self.assertEqual((done["mode"], done["status"], done["preview_run"], done["item_count"]), ("Apply", "Done", run["run_id"], 2))
		self.assertEqual(self.fake.calls, [(True, {}), (True, {}), (False, {})])
		self.assertEqual(self.fake.ids, [])

	def test_bot_cannot_apply_a_founder_job_but_the_founder_can(self):
		run = self.preview("founder_job")["run_id"]
		self.assertIsNone(self.apply(run, "founder_job"))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.assertEqual(self.founder_fake.ids, ["PC-9"])
		self.site.response.clear()
		self.site.login("f@x.test", [F])
		done = self.apply(run, "founder_job")
		self.assertEqual(done["status"], "Done")
		self.assertEqual(self.founder_fake.ids, [])

	def test_the_founder_may_apply_a_bot_job_too(self):
		run = self.preview()["run_id"]
		self.site.login("f@x.test", [F])
		self.assertEqual(self.apply(run)["mode"], "Apply")

	def test_an_unknown_job_is_not_found(self):
		self.assertIsNone(self.preview("nope"))
		assert_error_envelope(self.site.error, "NOT_FOUND")


class TestPreviewRequired(Base):
	def test_apply_without_a_preview_is_refused(self):
		self.assertIsNone(self.apply(None))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertEqual(self.fake.calls, [])

	def test_an_unknown_preview_id_is_not_found(self):
		self.assertIsNone(self.apply("JOB-99999"))
		assert_error_envelope(self.site.error, "NOT_FOUND")

	def test_a_preview_of_another_job_does_not_count(self):
		run = self.preview("founder_job")["run_id"]
		self.assertIsNone(self.apply(run, "fake_job"))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_different_params_from_the_preview_are_refused(self):
		run = self.preview(params={"mode": "a"})["run_id"]
		self.assertIsNone(self.apply(run, params={"mode": "b"}))
		self.assertEqual(self.site.error["error"]["field"], "params")

	def test_an_apply_row_is_not_a_preview(self):
		done = self.apply(self.preview()["run_id"])
		self.assertIsNone(self.apply(done["run_id"]))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_a_preview_older_than_two_hours_is_refused_and_one_inside_is_fine(self):
		run = self.preview()["run_id"]
		self.now = self.site.clock + timedelta(hours=1, minutes=59)
		self.assertEqual(self.apply(run)["status"], "Done")
		self.fake.ids = ["PC-1"]
		self.now = self.site.clock + timedelta(hours=2, minutes=1)
		self.site.response.clear()
		self.assertIsNone(self.apply(run))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_a_preview_by_another_user_counts(self):
		self.site.login("l@x.test", [L])
		run = self.preview()["run_id"]
		self.site.login("bot@x.test", [V])
		self.assertEqual(self.apply(run)["status"], "Done")


class TestScope(Base):
	def test_growth_since_the_preview_is_refused_and_nothing_changes(self):
		run = self.preview()["run_id"]
		self.fake.ids.append("PC-3")
		self.assertIsNone(self.apply(run))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertEqual(self.fake.ids, ["PC-1", "PC-2", "PC-3"])
		self.assertFalse(any(c[0] is False for c in self.fake.calls))

	def test_shrinking_is_fine(self):
		run = self.preview()["run_id"]
		self.fake.ids.remove("PC-1")
		done = self.apply(run)
		self.assertEqual([i["id"] for i in done["items"]], ["PC-2"])

	def test_a_swapped_item_counts_as_growth(self):
		run = self.preview()["run_id"]
		self.fake.ids = ["PC-1", "PC-7"]
		self.assertIsNone(self.apply(run))

	def test_a_job_over_its_cap_is_previewed_cut_but_never_applied(self):
		self.fake.ids = [f"PC-{i}" for i in range(8)]
		run = self.preview()
		self.assertEqual((run["item_count"], len(run["items"]), run["truncated"]), (8, 5, True))
		self.assertIsNone(self.apply(run["run_id"]))
		self.assertEqual(self.site.error["error"]["field"], "params")
		self.assertEqual(len(self.fake.ids), 8)


class TestIdempotency(Base):
	def test_a_repeated_preview_request_id_returns_the_same_run(self):
		a = self.preview(request_id="same")
		b = self.preview(request_id="same")
		self.assertEqual(a["run_id"], b["run_id"])
		self.assertEqual(len(self.runs()), 1)

	def test_a_repeated_apply_request_id_runs_the_job_once(self):
		run = self.preview()["run_id"]
		a = self.apply(run, request_id="go")
		b = self.apply(run, request_id="go")
		self.assertEqual(a["run_id"], b["run_id"])
		self.assertEqual(len([c for c in self.fake.calls if c[0] is False]), 1)
		self.assertEqual(len([r for r in self.runs() if r["mode"] == "Apply"]), 1)

	def test_request_id_is_required_and_cannot_change_values(self):
		self.assertIsNone(api.preview(job="fake_job", params={}, request_id=""))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.site.response.clear()
		self.preview(request_id="r")
		self.assertIsNone(self.preview("founder_job", request_id="r"))
		assert_error_envelope(self.site.error, "VALIDATION")


class TestLog(Base):
	def test_preview_writes_nothing_but_its_row(self):
		out = self.preview(params={"mode": "a"})
		self.assertEqual(self.fake.calls, [(True, {"mode": "a"})])
		row = self.runs()[0]
		self.assertEqual((row["job"], row["mode"], row["status"], row["run_by"]), ("fake_job", "Preview", "Done", "bot@x.test"))
		self.assertEqual(json.loads(row["params_json"]), {"mode": "a"})
		self.assertEqual(out["valid_until"] is not None, True)

	def test_a_failing_apply_leaves_a_failed_row_linked_to_its_preview(self):
		run = self.preview()["run_id"]
		self.fake.fail = True
		self.assertIsNone(self.apply(run))
		self.assertEqual(self.site.response["http_status_code"], 500)
		failed = [r for r in self.runs() if r["status"] == "Failed"]
		self.assertEqual((len(failed), failed[0]["mode"], failed[0]["preview_run"], failed[0]["error"]), (1, "Apply", run, "boom"))

	def test_runs_lists_newest_first_and_filters(self):
		p = self.preview()
		self.preview("founder_job")
		self.apply(p["run_id"])
		out = api.runs()
		assert_matches_shape(out, "jobs.runs")
		self.assertEqual([r["mode"] for r in out["items"]], ["Apply", "Preview", "Preview"])
		self.assertEqual(len(api.runs(job="founder_job")["items"]), 1)
		self.assertEqual([r["mode"] for r in api.runs(mode="Apply")["items"]], ["Apply"])
		self.assertIsNone(api.runs(mode="Other"))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_job_run_doctype_is_read_only_in_desk(self):
		path = data_jobs_api.__file__.replace("services/studio/data_jobs_api.py", "").replace("services\\studio\\data_jobs_api.py", "")
		meta = json.load(open(path + "jarz_studio/doctype/studio_job_run/studio_job_run.json", encoding="utf8"))
		self.assertTrue(all(f.get("read_only") for f in meta["fields"]))
		for perm in meta["permissions"]:
			self.assertFalse(perm.get("write") or perm.get("create") or perm.get("delete"), perm)


if __name__ == "__main__":
	unittest.main()
