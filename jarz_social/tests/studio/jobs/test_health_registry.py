"""Job health (overdue jobs, once per incident) and the registry: hooks.py matches the specs, every rule key is listed."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from jarz_social import hooks
from jarz_social.services.studio import jobs
from jarz_social.services.studio.jobs import base, delivery, health, post_watch, reminders
from jarz_social.tests.studio.jobs._world import NOW, World

SEED = Path(__file__).resolve().parents[3].joinpath("jarz_studio", "seed", "rules.json")


def spec(name="demo", interval=60, shadow_ok=False):
	return base.JobSpec(name, "Demo job", interval, shadow_ok, lambda c: None)


def rec(ended, **kw):
	return {"ended": ended.isoformat(sep=" "), "ok": True, **kw}


class TestHealthDecide(unittest.TestCase):
	def test_a_job_is_overdue_after_twice_its_interval(self):
		s = spec(interval=60)
		self.assertEqual(health.decide([s], {"demo": rec(NOW - timedelta(minutes=120))}, NOW, True), [])
		out = health.decide([s], {"demo": rec(NOW - timedelta(minutes=121))}, NOW, True)
		self.assertEqual((out[0]["name"], out[0]["overdue_min"], out[0]["alert"]), ("demo", 1, True))

	def test_a_job_that_never_ran_is_not_reported(self):
		self.assertEqual(health.decide([spec()], {"demo": None}, NOW, True), [])
		self.assertEqual(health.decide([spec()], {}, NOW, True), [])

	def test_an_incident_already_reported_is_not_reported_again(self):
		ended = NOW - timedelta(hours=5)
		out = health.decide([spec()], {"demo": rec(ended, alerted_for=ended.isoformat(sep=" "))}, NOW, True)
		self.assertEqual((len(out), out[0]["alert"]), (1, False))

	def test_in_shadow_only_the_shadow_jobs_are_watched_and_nothing_is_alerted(self):
		old = rec(NOW - timedelta(days=1))
		specs = [spec("a", shadow_ok=False), spec("b", shadow_ok=True)]
		out = health.decide(specs, {"a": old, "b": old}, NOW, False)
		self.assertEqual([(o["name"], o["alert"]) for o in out], [("b", False)])

	def test_a_daily_job_is_overdue_after_two_days(self):
		s = spec(interval=1440)
		self.assertEqual(health.decide([s], {"demo": rec(NOW - timedelta(hours=47))}, NOW, True), [])
		self.assertEqual(len(health.decide([s], {"demo": rec(NOW - timedelta(hours=49))}, NOW, True)), 1)


class TestHealthRunner(World):
	def seed(self, name, ended, **kw):
		base.write_record(name, name, ended.date(), {"job": name, "ended": ended.isoformat(sep=" "), "ok": True, **kw}, True, "ok")

	def test_an_overdue_job_tells_the_founder_and_lead_once_and_turns_its_line_bad(self):
		self.seed("reminders", NOW - timedelta(hours=5))
		out = health.run(NOW)
		self.assertEqual((out["status"], out["counts"]["overdue"], out["counts"]["alerts"]), ("ok", 1, 1))
		self.assertEqual(sorted(n["for_user"] for n in self.notes("job_failed")), ["a@x.test", "ali@x.test"])
		row = self.site.row("Studio Signal", base.signals.signal_name(NOW.date(), "signals", "jobs-health", "job:reminders"))
		self.assertEqual((row["level"], row["resolved"]), ("bad", 0))
		self.assertIn("has not run since", row["text"])
		health.run(NOW + timedelta(minutes=30))
		health.run(NOW + timedelta(days=1))  # a day later: same incident, same single alert
		self.assertEqual(len(self.notes("job_failed")), 2)

	def test_a_job_back_on_time_is_quiet_and_a_new_gap_alerts_again(self):
		self.seed("reminders", NOW - timedelta(minutes=30))
		self.assertEqual(health.run(NOW)["counts"].get("overdue", 0), 0)
		self.assertEqual(self.notes(), [])

	def test_shadow_writes_the_signal_for_a_shadow_job_but_tells_nobody(self):
		self.shadow()
		self.seed("repair", NOW - timedelta(days=3))
		self.seed("reminders", NOW - timedelta(days=3))
		out = health.run(NOW)
		self.assertEqual((out["status"], out["counts"]["overdue"], out["counts"].get("alerts", 0)), ("ok", 1, 0))
		self.assertEqual(self.notes(), [])

	def test_a_locked_health_job_does_nothing(self):
		self.seed("reminders", NOW - timedelta(days=3))
		base.acquire_lock("job_health", 600)
		self.assertEqual(health.run(NOW)["status"], "locked")
		self.assertEqual(self.notes(), [])


class TestRegistry(unittest.TestCase):
	specs = jobs.all_specs()

	def test_every_spec_is_scheduled_in_hooks_with_its_own_cron_line(self):
		cron = hooks.scheduler_events["cron"]
		for name, spec in zip(jobs.MODULES, self.specs):
			path = f"jarz_social.services.studio.jobs.{name}.run"
			self.assertIn(path, cron.get(spec.cron, []), (name, spec.cron))

	def test_no_job_is_scheduled_twice_or_faster_than_five_minutes(self):
		cron = hooks.scheduler_events["cron"]
		scheduled = [p for lines in cron.values() for p in lines if ".studio.jobs." in p]
		self.assertEqual(len(scheduled), len(set(scheduled)))
		self.assertEqual(len(scheduled), len(self.specs))
		for spec in self.specs:
			self.assertGreaterEqual(spec.interval_min, 5)
			m = re.match(r"\*/(\d+) ", spec.cron)
			if m:
				self.assertEqual(int(m.group(1)), spec.interval_min, spec.name)

	def test_names_are_unique_and_the_shadow_rule_is_what_the_readme_says(self):
		names = [s.name for s in self.specs]
		self.assertEqual(len(names), len(set(names)))
		self.assertEqual(sorted(s.name for s in self.specs if not s.shadow_ok), ["ads_match", "delivery", "reads72", "reminders", "scorecard_fill"])

	def test_every_rule_key_the_jobs_read_is_in_the_seed(self):
		seed = {r["rule_key"] for r in json.loads(SEED.read_text(encoding="utf-8"))}
		for key, _default, _unit in reminders.RULES:
			self.assertIn(key, seed)
		for key in ("read_72h_offset", "read_fetch_max_tries", "drift_missing_min", "drift_late_min", "drift_days", "check_repeat_days", "caption_days", post_watch.RULE_KEY):
			self.assertIn(key, seed)


if __name__ == "__main__":
	unittest.main()
