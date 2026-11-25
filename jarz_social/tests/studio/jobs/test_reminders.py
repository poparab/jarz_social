"""Reminders: the pure ``decide`` at its edges, then the runner on the fake site."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta

from jarz_social.services.studio.jobs import reminders
from jarz_social.tests.studio.jobs._world import NOW, World

EVENING = datetime(2026, 11, 25, 18, 0)
TH = {"version_hours": 24, "decision_hours": 24, "sent_back_days": 2}
F, L = ["a@x.test"], ["ali@x.test"]


def facts(**kw):
	return {"founders": F, "leads": L, **kw}


def shoot(date_="2026-11-26", status="Prep", prep=("Charge the camera", "Pack the jars"), crew=("k@x.test",)):
	return {"name": "SH-1", "title": "Aesthetics shoot", "shoot_date": date_, "status": status, "crew": list(crew), "prep_open": list(prep)}


class TestShootTomorrow(unittest.TestCase):
	def test_nothing_before_18_00(self):
		self.assertEqual(reminders.decide(facts(shoots=[shoot()]), datetime(2026, 11, 25, 17, 59), TH), [])

	def test_at_18_00_the_crew_and_founder_get_the_unfinished_prep(self):
		out = reminders.decide(facts(shoots=[shoot()]), EVENING, TH)
		self.assertEqual(len(out), 1)
		a = out[0]
		self.assertEqual(a["event"], "shoot_tomorrow")
		self.assertEqual(a["users"], ["k@x.test", "a@x.test"])
		self.assertIn("2 prep items", a["body"])
		self.assertIn("- Pack the jars", a["body"])
		self.assertEqual(a["route"], "/shoots/SH-1")
		self.assertEqual(a["doc"], ("Studio Shoot", "SH-1"))

	def test_no_unfinished_prep_no_reminder(self):
		self.assertEqual(reminders.decide(facts(shoots=[shoot(prep=())]), EVENING, TH), [])

	def test_only_tomorrow_and_only_open_shoots(self):
		for s in (shoot("2026-11-25"), shoot("2026-11-27"), shoot(status="Done"), shoot(status="Shot"), shoot(status="Skipped")):
			self.assertEqual(reminders.decide(facts(shoots=[s]), EVENING, TH), [], s)

	def test_a_long_prep_list_is_cut_and_counted(self):
		out = reminders.decide(facts(shoots=[shoot(prep=[f"item {i}" for i in range(8)])]), EVENING, TH)[0]
		self.assertIn("8 prep items", out["body"])
		self.assertIn("...and 3 more", out["body"])
		self.assertNotIn("item 7", out["body"])

	def test_tomorrow_is_read_across_a_month_end(self):
		out = reminders.decide(facts(shoots=[shoot("2026-12-01")]), datetime(2026, 11, 30, 19, 0), TH)
		self.assertEqual(len(out), 1)


class TestVersionsDecisionsTasks(unittest.TestCase):
	def version(self, hours):
		return {"name": "PC-1-v2", "piece": "PC-1", "title": "Reel one", "since": NOW - timedelta(hours=hours)}

	def test_a_version_waits_a_day_before_the_founder_is_nudged(self):
		self.assertEqual(reminders.decide(facts(versions=[self.version(23.9)]), NOW, TH), [])
		out = reminders.decide(facts(versions=[self.version(24)]), NOW, TH)
		self.assertEqual((out[0]["event"], out[0]["users"]), ("waited_too_long", F))
		self.assertEqual(out[0]["route"], "/inbox/approve/PC-1-v2")

	def test_twice_as_long_and_the_lead_is_told_too(self):
		self.assertEqual(reminders.decide(facts(versions=[self.version(47)]), NOW, TH)[0]["users"], F)
		self.assertEqual(reminders.decide(facts(versions=[self.version(48)]), NOW, TH)[0]["users"], F + L)

	def test_a_decision_waits_then_the_founder_is_told(self):
		d = {"name": "DEC-1", "question": "Which hook?", "since": NOW - timedelta(hours=30)}
		out = reminders.decide(facts(decisions=[d]), NOW, TH)
		self.assertEqual((out[0]["event"], out[0]["route"]), ("decision_waiting", "/inbox/decisions/DEC-1"))
		fresh = {**d, "since": NOW - timedelta(hours=2)}
		self.assertEqual(reminders.decide(facts(decisions=[fresh]), NOW, TH), [])

	def test_sent_back_untouched_for_two_days_tells_the_owner_else_the_lead(self):
		p = {"piece": "PC-2", "title": "Static two", "owners": ["k@x.test"], "since": NOW - timedelta(days=2)}
		self.assertEqual(reminders.decide(facts(sent_back=[p]), NOW, TH)[0]["users"], ["k@x.test"])
		self.assertEqual(reminders.decide(facts(sent_back=[{**p, "since": NOW - timedelta(days=1, hours=23)}]), NOW, TH), [])
		self.assertEqual(reminders.decide(facts(sent_back=[{**p, "owners": []}]), NOW, TH)[0]["users"], L)
		self.assertEqual(reminders.decide(facts(sent_back=[{**p, "since": None}]), NOW, TH), [])

	def test_a_task_is_overdue_the_day_after_its_due_date(self):
		t = {"name": "TASK-1", "text": "Send the files", "due": date(2026, 11, 24), "assignees": ["n@x.test"]}
		out = reminders.decide(facts(tasks=[t]), NOW, TH)
		self.assertEqual((out[0]["users"], out[0]["route"]), (["n@x.test"], "/today?task=TASK-1"))
		self.assertEqual(reminders.decide(facts(tasks=[{**t, "due": date(2026, 11, 25)}]), NOW, TH), [])
		self.assertEqual(reminders.decide(facts(tasks=[{**t, "due": None}]), NOW, TH), [])
		self.assertEqual(reminders.decide(facts(tasks=[{**t, "assignees": []}]), NOW, TH)[0]["users"], L)

	def test_an_action_with_nobody_to_tell_is_dropped(self):
		v = {"name": "V", "piece": "P", "title": "T", "since": NOW - timedelta(days=3)}
		self.assertEqual(reminders.decide({"founders": [], "leads": [], "versions": [v]}, NOW, TH), [])


class TestRunner(World):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Piece", name="PC-1", title="Reel one", stage="In review", archived=0, assignee="kareem", current_version="PC-1-v1")
		s.add("Studio Version", name="PC-1-v1", piece="PC-1", is_current=1, review_outcome=None, modified=NOW - timedelta(hours=30))
		s.add("Studio Piece", name="PC-2", title="Static two", stage="To edit", archived=0, assignee="noor", current_version="PC-2-v1", modified=NOW - timedelta(days=4))
		s.add("Studio Version", name="PC-2-v1", piece="PC-2", is_current=1, review_outcome="Fix", reviewed_at=NOW - timedelta(days=3))
		s.add("Studio Piece", name="PC-3", title="Fresh", stage="To edit", archived=0, assignee="noor", current_version="PC-3-v1", modified=NOW - timedelta(hours=3))
		s.add("Studio Version", name="PC-3-v1", piece="PC-3", is_current=1, review_outcome="Fix", reviewed_at=NOW - timedelta(hours=3))
		s.add("Studio Decision", name="DEC-1", question="Which hook?", status="Open", waiting_since=NOW - timedelta(hours=40))
		s.add("Studio Task", name="TASK-1", kind="todo", text="Send the files", due=date(2026, 11, 20), done=0, skipped=0, archived=0, assignee="noor")
		s.add("Studio Shoot", name="SH-1", title="Aesthetics", shoot_date="2026-11-26", status="Prep", archived=0, assignee="kareem")
		s.add("Studio Task", name="PREP-1", kind="prep", text="Pack the jars", shoot="SH-1", done=0, skipped=0, archived=0, sort_order=1)
		s.add("Studio Task", name="PREP-2", kind="prep", text="Done already", shoot="SH-1", done=1, skipped=0, archived=0, sort_order=2)

	def test_every_reminder_goes_to_the_right_person(self):
		out = reminders.run(EVENING)
		self.assertEqual(out["status"], "ok")
		self.assertEqual(out["counts"]["due"], 5)
		self.assertEqual(sorted(n["for_user"] for n in self.notes("shoot_tomorrow")), ["a@x.test", "k@x.test"])
		self.assertEqual([n["for_user"] for n in self.notes("decision_waiting")], ["a@x.test"])
		waited = {(n["for_user"], n["document_name"]) for n in self.notes("waited_too_long")}
		self.assertEqual(waited, {("a@x.test", "PC-1-v1"), ("n@x.test", "PC-2"), ("n@x.test", "TASK-1")})
		prep = self.notes("shoot_tomorrow")[0]["email_content"]
		self.assertIn("Pack the jars", prep)
		self.assertNotIn("Done already", prep)

	def test_a_second_run_the_same_day_sends_nothing_more(self):
		reminders.run(EVENING)
		n = len(self.notes())
		out = reminders.run(EVENING + timedelta(hours=1))
		self.assertEqual(len(self.notes()), n)
		self.assertEqual(out["status"], "ok")

	def test_it_does_not_run_in_shadow(self):
		self.shadow()
		self.assertEqual(reminders.run(EVENING)["status"], "shadow")
		self.assertEqual(self.notes(), [])

	def test_a_locked_job_does_nothing(self):
		from jarz_social.services.studio.jobs import base

		base.acquire_lock("reminders", 600)
		self.assertEqual(reminders.run(EVENING)["status"], "locked")
		self.assertEqual(self.notes(), [])

	def test_one_failing_notification_does_not_stop_the_others(self):
		real = reminders.notify.notify

		def flaky(event, *a, **k):
			if event == "decision_waiting":
				raise RuntimeError("push store down")
			return real(event, *a, **k)

		from unittest import mock

		with mock.patch.object(reminders.notify, "notify", flaky):
			out = reminders.run(EVENING)
		self.assertEqual(out["counts"]["errors"], 1)
		self.assertEqual(out["status"], "ok")
		self.assertTrue(self.notes("waited_too_long"))
		self.assertTrue(self.notes("shoot_tomorrow"))

	def test_thresholds_come_from_the_rules_with_a_fallback(self):
		self.assertEqual(reminders.thresholds(), TH)


if __name__ == "__main__":
	unittest.main()
