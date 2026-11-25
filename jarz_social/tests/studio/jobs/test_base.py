"""The shared job runner: mode, lock, health record, failure isolation, time helpers."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timezone

from jarz_social.services.studio.jobs import base
from jarz_social.tests.studio.jobs._world import NOW, World


def spec(runner, name="demo", interval=60, shadow_ok=False):
	return base.JobSpec(name, "Demo job", interval, shadow_ok, runner)


class TestSpec(unittest.TestCase):
	def test_no_job_runs_more_often_than_every_five_minutes(self):
		base.JobSpec("x", "X", 5, True, lambda c: None)
		with self.assertRaises(ValueError):
			base.JobSpec("x", "X", 4, True, lambda c: None)


class TestTime(unittest.TestCase):
	def test_aware_times_become_cairo_wall_time_with_dst(self):
		winter = datetime(2026, 11, 25, 21, 30, tzinfo=timezone.utc)
		summer = datetime(2026, 7, 1, 20, 30, tzinfo=timezone.utc)
		self.assertEqual(base.wall(winter), datetime(2026, 11, 25, 23, 30))  # UTC+2
		self.assertEqual(base.wall(summer), datetime(2026, 7, 1, 23, 30))  # UTC+3 (Egypt keeps summer time)

	def test_naive_and_text_values_are_taken_as_cairo(self):
		self.assertEqual(base.wall(datetime(2026, 11, 25, 9, 0)), datetime(2026, 11, 25, 9, 0))
		self.assertEqual(base.wall("2026-11-25 09:00:00"), datetime(2026, 11, 25, 9, 0))
		self.assertEqual(base.wall(date(2026, 11, 25)), datetime(2026, 11, 25, 0, 0))
		self.assertIsNone(base.wall(None))
		self.assertIsNone(base.wall(""))


class TestRunJob(World):
	def test_a_job_that_notifies_does_not_run_in_shadow(self):
		self.shadow()
		calls = []
		out = base.run_job(spec(lambda c: calls.append(1)), NOW)
		self.assertEqual(out["status"], "shadow")
		self.assertEqual(calls, [])
		self.assertEqual(self.signals("jobs-health"), [])

	def test_a_signal_only_job_runs_in_shadow_and_records_itself(self):
		self.shadow()
		out = base.run_job(spec(lambda c: c.count("found", 2), shadow_ok=True), NOW)
		self.assertEqual(out["status"], "ok")
		row = self.signals("jobs-health")[0]
		self.assertEqual(row["signal_key"], "job:demo")
		self.assertTrue(row["resolved"])
		body = json.loads(row["ids_json"])
		self.assertEqual(body["counts"], {"found": 2})
		self.assertTrue(body["ok"])
		self.assertIsNotNone(body["started"])

	def test_a_second_run_the_same_day_updates_the_same_health_row(self):
		base.run_job(spec(lambda c: c.count("n")), NOW)
		base.run_job(spec(lambda c: c.count("n", 3)), NOW)
		rows = self.signals("jobs-health")
		self.assertEqual(len(rows), 1)
		self.assertEqual(json.loads(rows[0]["ids_json"])["counts"], {"n": 3})

	def test_a_held_lock_skips_the_run_and_a_finished_run_frees_it(self):
		calls = []
		sp = spec(lambda c: calls.append(1))
		token = base.acquire_lock("demo", 600)
		self.assertIsNotNone(token)
		self.assertIsNone(base.acquire_lock("demo", 600))
		self.assertEqual(base.run_job(sp, NOW)["status"], "locked")
		self.assertEqual(calls, [])
		base.release_lock("demo", token)
		self.assertEqual(base.run_job(sp, NOW)["status"], "ok")
		self.assertEqual(base.run_job(sp, NOW)["status"], "ok")  # the lock was released again
		self.assertEqual(len(calls), 2)

	def test_a_lock_of_another_job_does_not_block(self):
		base.acquire_lock("other", 600)
		self.assertEqual(base.run_job(spec(lambda c: None), NOW)["status"], "ok")

	def test_one_bad_item_does_not_stop_the_rest(self):
		done = []

		def boom():
			raise ValueError("bad row")

		def runner(ctx):
			ctx.item("a", done.append, "a")
			ctx.item("b", boom)
			ctx.item("c", done.append, "c")

		out = base.run_job(spec(runner), NOW)
		self.assertEqual(done, ["a", "c"])
		self.assertEqual(out["status"], "ok")
		self.assertEqual(out["counts"]["errors"], 1)
		self.assertIn("b: bad row", out["errors"][0])
		self.assertEqual(self.notes("job_failed"), [])
		self.assertTrue(self.signals("jobs-health")[0]["resolved"])

	def test_a_crash_is_recorded_and_the_founder_and_lead_hear_once(self):
		def crash(ctx):
			raise RuntimeError("meta is down")

		first = base.run_job(spec(crash), NOW)
		self.assertEqual(first["status"], "failed")
		row = self.signals("jobs-health")[0]
		self.assertEqual(row["level"], "bad")
		self.assertFalse(row["resolved"])
		self.assertIn("meta is down", row["text"])
		told = sorted(n["for_user"] for n in self.notes("job_failed"))
		self.assertEqual(told, ["a@x.test", "ali@x.test"])
		base.run_job(spec(crash), NOW)  # still failing: no second message
		self.assertEqual(len(self.notes("job_failed")), 2)
		self.assertEqual(json.loads(self.signals("jobs-health")[0]["ids_json"])["ok"], False)

	def test_a_new_failure_after_a_good_run_tells_them_again(self):
		state = {"fail": True}

		def runner(ctx):
			if state["fail"]:
				raise RuntimeError("x")

		base.run_job(spec(runner), NOW)
		state["fail"] = False
		base.run_job(spec(runner), NOW)
		self.assertTrue(self.signals("jobs-health")[0]["resolved"])
		self.site.tables["Notification Log"].clear()
		state["fail"] = True
		base.run_job(spec(runner), NOW)
		self.assertEqual(len(self.notes("job_failed")), 2)

	def test_every_item_failing_counts_as_a_failed_run(self):
		def runner(ctx):
			ctx.item("a", lambda: 1 / 0)
			ctx.item("b", lambda: 1 / 0)

		self.assertEqual(base.run_job(spec(runner), NOW)["status"], "failed")

	def test_a_failure_in_shadow_writes_a_signal_but_tells_nobody(self):
		self.shadow()

		def crash(ctx):
			raise RuntimeError("x")

		self.assertEqual(base.run_job(spec(crash, shadow_ok=True), NOW)["status"], "failed")
		self.assertEqual(self.notes(), [])
		self.assertEqual(self.signals("jobs-health")[0]["level"], "bad")

	def test_the_time_the_runner_sees_is_cairo_wall_time(self):
		seen = []
		base.run_job(spec(lambda c: seen.append(c.now)), datetime(2026, 11, 25, 21, 30, tzinfo=timezone.utc))
		self.assertEqual(seen, [datetime(2026, 11, 25, 23, 30)])


class TestWriteSignals(World):
	def test_a_rerun_replaces_the_days_rows_and_resolves_the_fixed_ones(self):
		today = date(2026, 11, 25)
		rows = [{"key": "a", "text": "one"}, {"key": "b", "text": "two"}]
		self.assertEqual(base.write_signals("jobs-x", rows, today), 2)
		base.write_signals("jobs-x", rows[:1], today)
		live = self.signals("jobs-x", resolved=False)
		self.assertEqual([r["signal_key"] for r in live], ["a"])
		self.assertEqual([r["signal_key"] for r in self.signals("jobs-x", resolved=True)], ["b"])
		base.write_signals("jobs-x", rows, today)  # b is back
		self.assertEqual(sorted(r["signal_key"] for r in self.signals("jobs-x", resolved=False)), ["a", "b"])
		self.assertEqual(len(self.signals("jobs-x")), 2)


class TestRule(World):
	def test_an_unknown_rule_fails_loudly(self):
		with self.assertRaises(Exception):
			base.rule("not_a_rule_yet")

	def test_a_rule_row_is_read(self):
		from jarz_social.services.studio import rules

		self.site.add("Studio Rule", name="remind_version_hours", rule_key="remind_version_hours", default_value=30, unit="hours")
		rules.clear_cache()
		self.assertEqual(base.rule("remind_version_hours"), 30)


if __name__ == "__main__":
	unittest.main()
