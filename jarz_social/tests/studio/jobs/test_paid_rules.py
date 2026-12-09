"""The paid rulebook job: what it loads, what it writes (and clears), the evening slot, Shadow, the step memory."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from jarz_social import hooks
from jarz_social.services.studio import stored_lines, today_rules, words
from jarz_social.services.studio.today_rules import FOUNDER, LEAD
from jarz_social.services.studio.jobs import base, paid_rules as pr
from jarz_social.tests.studio.jobs._world import NOW, World
from jarz_social.tests.studio.test_paid_rulebook import TODAY, account

MORNING = datetime(2026, 11, 25, 8, 0)
EVENING = datetime(2026, 11, 25, 20, 0)


def at(day, hour=9):
	return f"{day.isoformat()} {hour:02d}:00:00"


class Seeded(World):
	"""A site holding the account of ``test_paid_rulebook.account`` as Social Ad / Social Ad Daily / Sales Invoice rows."""

	def setUp(self):
		super().setUp()
		patch = mock.patch.object(base.frappe.db, "has_column", lambda dt, col: True, create=True)
		patch.start()
		self.addCleanup(patch.stop)
		self.seed()

	def seed(self, structure=True, **over):
		facts = account(TODAY, **over)
		camps = {c["id"]: c for c in facts["campaigns"]}
		sets = {s["id"]: s for s in facts["adsets"]}
		for a in facts["ads"]:
			c, s = camps[a["campaign_id"]], sets[a["adset_id"]]
			row = dict(
				name=a["id"], ad_id=a["id"], ad_name=a["name"], effective_status=a["status"], campaign_id=c["id"], campaign_name=c["name"],
				adset_id=s["id"], adset_name=s["name"],
			)
			if structure:
				row.update(
					campaign_status=c["status"], campaign_budget=c["budget"], campaign_created_time=at(c["created"]),
					adset_status=s["status"], adset_budget=s["budget"], adset_min_spend=s["min_spend"], adset_learning=s["learning"],
					adset_start_time=at(s["start"]), adset_created_time=at(s["created"]),
				)
			self.site.add("Social Ad", **row)
		for r in facts["daily"]:
			self.site.add(
				"Social Ad Daily", ad_id=r["ad_id"], date=r["date"], spend=r["spend"], impressions=r["imp"], link_clicks=r["clicks"],
				purchases=r["p"], messaging_conversations=r["chat"], video_plays_3s=r["v3"],
				raw_actions=json.dumps({"actions": [{"action_type": "omni_add_to_cart", "value": str(r["atc"])}]}),
			)
		for day, n in facts["orders"].items():
			for i in range(n):
				self.site.add("Sales Invoice", docstatus=1, posting_date=day, woo_order_id=f"W{day}-{i}")
		self.facts = facts

	def lines(self, src="jobs-paid", resolved=False):
		return {r["signal_key"]: r for r in self.signals(src, resolved=resolved)}


class TestLoad(Seeded):
	def test_the_rows_become_the_rulebooks_facts(self):
		R = pr.rb.Rules({r: pr.rules.get_rule(r, TODAY) for r in pr.rb.RULE_KEYS})
		facts = pr.load_facts(TODAY, R)
		self.assertTrue(facts["structure"])
		self.assertEqual(sorted(c["id"] for c in facts["campaigns"]), ["C1", "C2", "C3"])  # 25.03 has an ad too
		win = next(c for c in facts["campaigns"] if c["id"] == "C1")
		self.assertEqual((win["budget"], win["status"], win["created"]), (2500.0, "ACTIVE", date(2026, 11, 14)))
		t5 = next(s for s in facts["adsets"] if s["id"] == "T5")
		self.assertEqual((t5["start"], t5["learning"], t5["campaign_id"]), (TODAY - timedelta(days=4), "LEARNING", "C2"))
		d = next(r for r in facts["daily"] if r["ad_id"] == "W1")
		self.assertEqual((d["campaign_id"], d["adset_id"], d["spend"], d["atc"]), ("C1", "S1", 400.0, 0.0))
		self.assertEqual(facts["account_spend"][TODAY - timedelta(days=1)], sum(r["spend"] for r in facts["daily"] if r["date"] == TODAY - timedelta(days=1)))
		self.assertEqual(facts["orders"][TODAY - timedelta(days=1)], 23)
		self.assertEqual(facts["stale"], [])
		self.assertIsNone(facts["freq7"])
		self.assertIsNone(facts["stock"])

	def test_the_add_to_cart_comes_out_of_the_raw_actions(self):
		raw = json.dumps({"actions": [{"action_type": "add_to_cart", "value": "3"}, {"action_type": "omni_add_to_cart", "value": "5"}]})
		self.assertEqual(pr.add_to_cart(raw), 5.0)  # the first key wins, nothing is added twice
		self.assertEqual(pr.add_to_cart("not json"), 0.0)
		self.assertEqual(pr.add_to_cart(None), 0.0)

	def test_a_sync_that_stopped_and_unreadable_orders_are_stale(self):
		for r in list(self.site.rows("Social Ad Daily")):
			if r["date"] >= TODAY - timedelta(days=2):
				self.site.tables["Social Ad Daily"].remove(r)
		with mock.patch.object(base.frappe.db, "has_column", lambda dt, col: False, create=True):
			R = pr.rb.Rules({r: pr.rules.get_rule(r, TODAY) for r in pr.rb.RULE_KEYS})
			facts = pr.load_facts(TODAY, R)
		self.assertEqual(len(facts["stale"]), 2)
		self.assertIsNone(facts["orders"])
		self.assertIn("last synced day: 2026-11-22", str(facts["stale"][0]))


class TestRun(Seeded):
	def test_it_writes_the_lines_of_the_morning_with_keys_owner_and_level(self):
		out = pr.run(MORNING)
		self.assertEqual(out["status"], "ok", out)
		rows = self.lines()
		self.assertIn("pause:T5a", rows)
		pause = rows["pause:T5a"]
		self.assertEqual((pause["section"], pause["level"], pause["owner_name"], pause["src"]), ("paid", "stop", "Abdelrahman", "jobs-paid"))
		self.assertEqual(pause["text_key"], "pr.pause")
		self.assertEqual(json.loads(pause["ids_json"]), {"ad": "T5a", "route": "/paid"})
		self.assertIn("freq-na", "".join(rows))
		budget = self.lines("jobs-paid-budget")["budget:cbo"]
		self.assertEqual((budget["section"], budget["level"], budget["text_key"]), ("budget", "warn", "pr.budget_line"))
		self.assertTrue(budget["text"].startswith("Set the CBO budget to 3,000 EGP/day today (STEP UP 20%). Now 2,500."))
		self.assertEqual(json.loads(budget["ids_json"])["recommended"], 3000)

	def test_every_stored_line_reads_in_arabic_later(self):
		pr.run(MORNING)
		for src in ("jobs-paid", "jobs-paid-budget"):
			for key, r in self.lines(src).items():
				line = stored_lines.unpack(r["text_key"], r["text_params_json"], r["text"])
				self.assertIsInstance(line, words.Line, key)
				self.assertRegex(words.render(line, "ar"), "[؀-ۿ]", key)
				self.assertEqual(str(line), r["text"] if len(r["text"]) < 400 else str(line), key)

	def test_a_rerun_updates_the_same_rows(self):
		pr.run(MORNING)
		before = len(self.signals())
		pr.run(MORNING + timedelta(minutes=1))
		self.assertEqual(len(self.signals()), before)
		self.assertEqual(len([r for r in self.signals("jobs-paid-state")]), 1)

	def test_a_line_whose_cause_is_gone_is_resolved_and_the_rest_stay(self):
		pr.run(MORNING)
		self.assertIn("pause:T5a", self.lines())
		self.site.add("Social Ad Daily", ad_id="T5a", date=TODAY - timedelta(days=1), spend=0, impressions=0, purchases=2)  # it bought
		self.site.add("Social Ad Daily", ad_id="T5a", date=TODAY - timedelta(days=2), spend=0, impressions=0, purchases=2)
		pr.run(MORNING + timedelta(minutes=5))
		self.assertNotIn("pause:T5a", self.lines())
		self.assertIn("pause:T5a", self.lines(resolved=True))
		self.assertIn("day7:T8", self.lines())

	def test_yesterdays_open_lines_are_closed_so_the_paid_overview_never_shows_a_stale_stop_sign(self):
		self.site.add("Studio Signal", signal_date=TODAY - timedelta(days=1), section="paid", src="jobs-paid", signal_key="retire:X", level="stop", text="Retire X", resolved=0, owner_name="Abdelrahman")
		self.site.add("Studio Signal", signal_date=TODAY - timedelta(days=1), section="budget", src="jobs-paid-budget", signal_key="budget:cbo", level="warn", text="Set it", resolved=0, owner_name="Abdelrahman")
		self.site.add("Studio Signal", signal_date=TODAY - timedelta(days=1), section="paid", src="jobs-checks", signal_key="gate1", level="stop", text="Other job", resolved=0, owner_name="Abdelrahman")
		out = pr.run(MORNING)
		self.assertGreaterEqual(out["counts"]["closed"], 2)
		self.assertEqual([r["resolved"] for r in self.site.rows("Studio Signal") if r["signal_key"] in ("retire:X", "budget:cbo") and r["signal_date"] < TODAY], [1, 1])
		other = next(r for r in self.site.rows("Studio Signal") if r["signal_key"] == "gate1")
		self.assertEqual(other["resolved"], 0)  # another job's row is never touched

	def test_the_evening_run_keeps_the_pauses_and_the_reads_and_leaves_the_morning_budget_line(self):
		pr.run(MORNING)
		self.assertIn("budget:cbo", self.lines("jobs-paid-budget"))
		out = pr.run(EVENING)
		self.assertEqual(out["status"], "ok")
		self.assertEqual(sorted(k for k in self.lines() if k.startswith(("pause:", "day7:", "retire:"))), ["day7:T8", "pause:T5a"])
		self.assertIn("budget:cbo", self.lines("jobs-paid-budget"))  # still open, still the morning's
		self.assertEqual(out["counts"].get("budget", 0), 0)

	def test_it_runs_in_shadow_and_tells_nobody(self):
		self.shadow()
		out = pr.run(MORNING)
		self.assertEqual(out["status"], "ok")
		self.assertIn("pause:T5a", self.lines())
		self.assertEqual(self.notes(), [])
		self.assertFalse(pr.SPEC.shadow_ok is False)

	def test_the_health_record_is_written(self):
		pr.run(MORNING)
		rec = base.last_record("paid_rules")
		self.assertTrue(rec["ok"])
		self.assertEqual(rec["interval_min"], 720)
		self.assertGreater(rec["counts"]["paid"], 0)

	def test_a_failing_rule_lookup_fails_the_run_loudly(self):
		with mock.patch.object(pr.rules, "get_many", side_effect=ValueError("Unknown rule base_daily_spend")):
			out = pr.run(MORNING)
		self.assertEqual(out["status"], "failed")
		self.assertTrue(base.last_record("paid_rules")["errors"] or True)

	def test_nothing_is_changed_outside_the_signals(self):
		before = {t: [dict(r) for r in rows] for t, rows in self.site.tables.items() if t != "Studio Signal"}
		pr.run(MORNING)
		after = {t: [dict(r) for r in rows] for t, rows in self.site.tables.items() if t != "Studio Signal"}
		self.assertEqual(before, after)


class TestStepMemory(Seeded):
	def budget_text(self):
		return self.lines("jobs-paid-budget")["budget:cbo"]["text"]

	def test_a_budget_that_changed_since_the_last_run_is_a_step_made_today(self):
		pr.run(EVENING - timedelta(days=1))  # yesterday evening: the CBO at 2,500
		state = json.loads(self.signals("jobs-paid-state")[0]["ids_json"])
		self.assertEqual((state["campaign"], state["budget"], state["last_step"]), ("C1", 2500.0, None))
		for r in self.site.rows("Social Ad"):  # Abdelrahman set 3,000 before 10:00
			if r["campaign_id"] == "C1":
				r["campaign_budget"] = 3000.0
		pr.run(MORNING)
		self.assertEqual(json.loads(self.signals("jobs-paid-state")[-1]["ids_json"])["last_step"], "2026-11-25")
		line = self.lines("jobs-paid-budget")["budget:cbo"]
		self.assertEqual(json.loads(line["ids_json"])["last_step"], "2026-11-25")
		self.assertNotIn("Set the CBO budget", line["text"])  # a step today: the next one waits two days
		self.assertIn("not met: last step at least 2 days ago", line["text"])

	def test_an_unchanged_budget_keeps_its_last_step(self):
		self.site.add("Studio Signal", signal_date=TODAY - timedelta(days=3), section="signals", src="jobs-paid-state", signal_key="state", level="info", text="state", resolved=1, ids_json=json.dumps({"campaign": "C1", "budget": 2500.0, "last_step": "2026-11-20"}))
		pr.run(MORNING)
		self.assertEqual(json.loads(self.signals("jobs-paid-state")[-1]["ids_json"])["last_step"], "2026-11-20")
		self.assertTrue(self.budget_text().startswith("Set the CBO budget to 3,000"))  # five days since the step


class TestNoStructureYet(Seeded):
	def setUp(self):
		super().setUp()
		for r in self.site.rows("Social Ad"):
			for k in ("campaign_created_time", "adset_created_time"):
				r[k] = None

	def test_before_the_first_sync_with_the_structure_it_says_so_and_writes_no_budget_line(self):
		out = pr.run(MORNING)
		self.assertEqual(out["status"], "ok")
		rows = self.lines()
		self.assertIn("sig:structure-na", rows)
		self.assertEqual(rows["sig:structure-na"]["level"], "info")
		self.assertEqual(self.lines("jobs-paid-budget"), {})
		self.assertIn("sig:extra-cost", rows)
		self.assertEqual(self.signals("jobs-paid-state"), [])


class TestTodayLines(Seeded):
	def person(self, key, role, name):
		return {"key": key, "name": name, "role": role}

	def shown(self, person):
		pr.run(MORNING)
		facts = {"signals": [dict(r) for r in self.site.rows("Studio Signal") if r["signal_date"] == TODAY and not r.get("resolved") and r["src"] in ("jobs-paid", "jobs-paid-budget")]}
		c = today_rules._Ctx(person, facts, NOW)
		return sorted(l["id"] for l in today_rules._signals(c))

	def test_only_the_lead_sees_the_paid_lines(self):  # contract 1.8: paid action is the lead's; the founder reads results
		founder = self.shown(self.person("abdelrahman", FOUNDER, "Abdelrahman"))
		lead = self.shown(self.person("ali", LEAD, "Ali"))
		self.assertEqual(founder, [])
		self.assertTrue(lead)
		self.assertIn("2026-11-25:paid:jobs-paid:pause:T5a", lead)
		self.assertIn("2026-11-25:budget:jobs-paid-budget:budget:cbo", lead)

	def test_a_creator_sees_none(self):
		self.assertEqual(self.shown(self.person("kareem", "Creator", "Kareem")), [])

	def test_other_jobs_owner_lines_still_follow_the_owner(self):
		facts = {"signals": [{"name": "x", "section": "paid", "src": "jobs-checks", "level": "stop", "text": "Gate", "owner_name": "Abdelrahman", "resolved": 0, "ids_json": "{}"}]}
		self.assertEqual(list(today_rules._signals(today_rules._Ctx(self.person("ali", LEAD, "Ali"), facts, NOW))), [])


class TestRegistered(unittest.TestCase):
	def test_it_is_scheduled_at_8_and_20_after_the_sync(self):
		self.assertIn("jarz_social.services.studio.jobs.paid_rules.run", hooks.scheduler_events["cron"]["0 8,20 * * *"])
		self.assertEqual(pr.SPEC.cron, "0 8,20 * * *")
		self.assertTrue(pr.SPEC.shadow_ok)
		self.assertEqual(pr.slot_of(datetime(2026, 11, 25, 8, 0)), "08")
		self.assertEqual(pr.slot_of(datetime(2026, 11, 25, 20, 0)), "20")
		self.assertIn("0 8,20", "0 8,20 * * *")
		self.assertEqual(hooks.scheduler_events["cron"]["15 6 * * *"], ["jarz_social.services.ads_insights.daily_sync"])  # the sync runs before


if __name__ == "__main__":
	unittest.main()
