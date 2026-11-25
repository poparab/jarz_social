"""Sunday scorecard fill: week arithmetic, the numbers, the plan, the runner."""

from __future__ import annotations

import unittest
from unittest import mock
from datetime import date, datetime, timedelta

from jarz_social.services.studio.jobs import base, scorecard_fill as sf
from jarz_social.tests.studio.jobs._world import World

WEEK = date(2026, 11, 15)  # a Sunday
SUNDAY_MORNING = datetime(2026, 11, 22, 7, 0)


class TestWeek(unittest.TestCase):
	def test_the_week_is_the_last_one_that_has_ended(self):
		self.assertEqual(sf.last_completed_week(date(2026, 11, 22)), WEEK)  # Sunday: the week that ended yesterday
		self.assertEqual(sf.last_completed_week(date(2026, 11, 21)), date(2026, 11, 8))  # Saturday: this week is not over
		self.assertEqual(sf.last_completed_week(date(2026, 11, 25)), WEEK)  # Wednesday
		self.assertEqual(sf.last_completed_week(date(2026, 11, 28)), WEEK)
		self.assertEqual(sf.last_completed_week(date(2027, 1, 3)), date(2026, 12, 27))  # across the year end
		self.assertEqual(WEEK.weekday(), 6)


def daily(ad, day, spend, impressions, purchases, freq=1.0):
	return {"ad_id": ad, "date": day, "spend": spend, "impressions": impressions, "purchases": purchases, "frequency": freq}


class TestCompute(unittest.TestCase):
	def test_the_numbers(self):
		rows = [daily("A", "2026-11-15", 1000, 50000, 5, 1.2), daily("A", "2026-11-16", 1000, 50000, 5, 2.4), daily("B", "2026-11-16", 500, 20000, 0, 1.1)]
		first = {"A": date(2026, 11, 1), "B": date(2026, 11, 16)}  # A is 14 and 15 days old; B is new
		reads = [{"hold3_pct": 40, "avg_watch_time_ms": 6000}, {"hold3_pct": 50, "avg_watch_time_ms": 10000}]
		published = [{"studio_piece": "P1"}, {"studio_piece": "P1"}, {"studio_piece": "P2"}, {"studio_piece": None}]
		out = sf.compute(WEEK, rows, first, reads, published, 2)
		v = out["values"]
		self.assertEqual((v["ad_spend"], v["ad_purchases"], v["cost_per_purchase"]), (2500.0, 10, 250.0))
		self.assertEqual(v["cpm"], round(2500 * 1000 / 120000, 2))
		self.assertEqual((v["frequency_max"], v["new_creatives"]), (2.4, 1))
		self.assertEqual(v["young_ad_spend_share"], 20.0)  # only B (500 of 2500) is under 14 days old
		self.assertEqual((v["hold3_avg"], v["watch_avg_s"], v["pieces_posted"]), (45.0, 8.0, 2))
		self.assertEqual(out["lines"], [(sf.LINE_READS, "2"), (sf.LINE_MISSED, "2")])

	def test_an_empty_week_has_no_numbers_not_zeros_that_look_real(self):
		v = sf.compute(WEEK, [], {}, [], [], 0)["values"]
		self.assertEqual((v["ad_spend"], v["ad_purchases"], v["pieces_posted"], v["new_creatives"]), (0.0, 0, 0, 0))
		for k in ("cost_per_purchase", "cpm", "frequency_max", "young_ad_spend_share", "hold3_avg", "watch_avg_s"):
			self.assertIsNone(v[k], k)

	def test_the_measured_numbers_and_the_gates_are_never_filled_by_the_job(self):
		v = sf.compute(WEEK, [daily("A", "2026-11-15", 10, 100, 1)], {}, [], [], 0, orders=41)["values"]
		self.assertEqual(v["orders"], 41)  # website orders, counted from ERPNext
		for k in ("tagged_order_share", "cost_per_tagged_order", "cost_per_new_customer", "whatsapp_first_reply_min", "gate_pixel"):
			self.assertNotIn(k, v)  # these reach the card through service.scorecard_set

	def test_orders_that_erpnext_could_not_say_are_empty_and_never_wipe_a_written_number(self):
		built = sf.compute(WEEK, [], {}, [], [], 0)
		self.assertIsNone(built["values"]["orders"])
		existing = {"status": "Ready", "orders": 52, "lines": [{"label": l, "value": v, "source": "system"} for l, v in built["lines"]], "ad_spend": 0.0, "ad_purchases": 0,
			"pieces_posted": 0, "new_creatives": 0, "gates_held_weeks": 0}
		p = sf.plan(existing, built)
		self.assertNotIn("orders", p["set"])

	def test_weeks_the_gates_held(self):
		ok = {"gate_pixel": 1, "gate_holdout": 1, "gate_new_customer_cost": 1, "gate_frequency": 1, "gate_whatsapp": 1}
		prev = [{"week_start": WEEK - timedelta(days=7 * i), **ok} for i in (1, 2)] + [{"week_start": WEEK - timedelta(days=21), **ok, "gate_pixel": 0}]
		self.assertEqual(sf.held_weeks(True, WEEK, prev), 3)
		self.assertEqual(sf.held_weeks(False, WEEK, prev), 0)
		self.assertEqual(sf.held_weeks(True, WEEK, []), 1)
		gap = [{"week_start": WEEK - timedelta(days=14), **ok}]  # last week missing: the run is broken
		self.assertEqual(sf.held_weeks(True, WEEK, gap), 1)


class TestPlan(unittest.TestCase):
	built = {"values": {"ad_spend": 100.0, "ad_purchases": 2}, "lines": [("a", "1")]}

	def test_a_missing_card_is_created_ready_and_announced(self):
		p = sf.plan(None, self.built)
		self.assertEqual((p["action"], p["set"]["status"], p["tell"]), ("create", "Ready", True))

	def test_a_filling_card_becomes_ready_and_is_announced(self):
		p = sf.plan({"status": "Filling", "ad_spend": 100.0, "ad_purchases": 2}, self.built)
		self.assertEqual((p["action"], p["set"], p["tell"]), ("update", {"status": "Ready"}, True))

	def test_a_ready_card_with_the_same_numbers_is_left_alone(self):
		same = {"status": "Ready", "ad_spend": 100.0, "ad_purchases": 2, "lines": [{"label": "a", "value": "1", "source": "system"}]}
		self.assertEqual(sf.plan(same, self.built)["action"], "skip")

	def test_late_data_updates_a_ready_card_quietly(self):
		old = {"status": "Ready", "ad_spend": 90.0, "ad_purchases": 2, "lines": [{"label": "a", "value": "1", "source": "system"}]}
		p = sf.plan(old, self.built)
		self.assertEqual((p["action"], p["set"], p["tell"]), ("update", {"ad_spend": 100.0}, False))

	def test_a_reviewed_card_is_never_touched(self):
		self.assertEqual(sf.plan({"status": "Reviewed", "ad_spend": 1}, self.built)["action"], "skip")


class TestRunner(World):
	def setUp(self):
		super().setUp()
		s = self.site
		s.children["Studio Scorecard"] = {"lines": "Studio Scorecard Line"}
		s.add("Social Ad", ad_id="A", first_spend_date=date(2026, 11, 2))
		s.add("Social Ad", ad_id="B", first_spend_date=date(2026, 11, 16))
		for d, ad, spend, imp, pur in (("2026-11-15", "A", 800, 40000, 4), ("2026-11-16", "B", 200, 10000, 1), ("2026-11-29", "A", 999, 1, 1)):
			s.add("Social Ad Daily", ad_id=ad, date=d, spend=spend, impressions=imp, purchases=pur, frequency=1.5)
		s.add("Post Results", social_post="SP-1", age_bucket="72h", pulled_at=datetime(2026, 11, 17, 9, 0), hold3_pct=60, avg_watch_time_ms=7000)
		s.add("Social Post", name="SP-1", status="Published", studio_piece="PC-1", published_at=datetime(2026, 11, 16, 12, 0), slot_time=datetime(2026, 11, 16, 12, 0))
		s.add("Social Post", name="SP-2", status="Failed", studio_piece="PC-2", slot_time=datetime(2026, 11, 17, 12, 0))

	def card(self):
		return next((r for r in self.site.rows("Studio Scorecard") if r.get("week_start") == WEEK), None)

	def test_it_builds_the_last_week_and_tells_the_founder_and_the_lead(self):
		out = sf.run(SUNDAY_MORNING)
		self.assertEqual((out["status"], out["counts"]["created"], out["counts"]["told"]), ("ok", 1, 1))
		c = self.card()
		self.assertEqual((c["status"], c["ad_spend"], c["ad_purchases"], c["cost_per_purchase"], c["new_creatives"], c["pieces_posted"]), ("Ready", 1000.0, 5, 200.0, 1, 1))
		self.assertEqual((c["hold3_avg"], c["watch_avg_s"], c["week_end"]), (60.0, 7.0, date(2026, 11, 21)))
		labels = {(r["label"], r["value"], r["source"]) for r in self.site.rows("Studio Scorecard Line")}
		self.assertEqual(labels, {(sf.LINE_READS, "1", "system"), (sf.LINE_MISSED, "1", "system")})
		told = self.notes("scorecard_ready")
		self.assertEqual(sorted(n["for_user"] for n in told), ["a@x.test", "ali@x.test"])
		self.assertEqual(told[0]["link"], "/results?week=2026-11-15")

	def test_the_run_fills_orders_and_keeps_a_number_the_service_wrote_when_erpnext_cannot_say(self):
		with mock.patch.object(sf, "count_orders", return_value=41):
			sf.run(SUNDAY_MORNING)
		self.assertEqual(self.card()["orders"], 41)
		self.site.set_value("Studio Scorecard", self.card()["name"], "orders", 52)
		with mock.patch.object(sf, "count_orders", return_value=None):
			sf.run(SUNDAY_MORNING + timedelta(hours=1))
		self.assertEqual(self.card()["orders"], 52)

	def test_the_week_after_the_end_is_not_counted(self):
		sf.run(SUNDAY_MORNING)
		self.assertEqual(self.card()["ad_spend"], 1000.0)  # the 999 on 29 Nov is next week

	def test_a_second_run_changes_nothing_and_tells_nobody_again(self):
		sf.run(SUNDAY_MORNING)
		before = (dict(self.card()), len(self.notes()), len(self.site.rows("Studio Scorecard Line")))
		out = sf.run(SUNDAY_MORNING + timedelta(hours=1))
		self.assertEqual(out["counts"], {"unchanged": 1})
		self.assertEqual((dict(self.card()), len(self.notes()), len(self.site.rows("Studio Scorecard Line"))), before)

	def test_a_line_added_by_hand_survives_a_refresh(self):
		sf.run(SUNDAY_MORNING)
		self.site.add("Studio Scorecard Line", parent=self.card()["name"], parenttype="Studio Scorecard", label="Google Trends", value="up", source="person", idx=9)
		self.site.add("Social Ad Daily", ad_id="A", date="2026-11-17", spend=100, impressions=1000, purchases=1, frequency=1.0)
		out = sf.run(SUNDAY_MORNING + timedelta(days=1))
		self.assertEqual(out["counts"], {"updated": 1})
		self.assertEqual(self.card()["ad_spend"], 1100.0)
		self.assertIn(("Google Trends", "person"), {(r["label"], r["source"]) for r in self.site.rows("Studio Scorecard Line")})
		self.assertEqual(len(self.notes("scorecard_ready")), 2)  # no third message

	def test_a_reviewed_card_is_not_touched(self):
		self.site.add("Studio Scorecard", name="SC-2026-11-15", week_start=WEEK, status="Reviewed", ad_spend=1.0)
		out = sf.run(SUNDAY_MORNING)
		self.assertEqual(out["counts"], {"reviewed": 1})
		self.assertEqual(self.card()["ad_spend"], 1.0)

	def test_a_failing_write_is_isolated_and_logged(self):
		self.site.validators["Studio Scorecard"] = lambda doc: (_ for _ in ()).throw(ValueError("validation said no"))
		out = sf.run(SUNDAY_MORNING)
		self.assertEqual(out["status"], "failed")  # its only item failed
		self.assertIsNone(self.card())
		self.assertEqual(self.notes("scorecard_ready"), [])

	def test_it_does_not_run_in_shadow_and_not_twice_at_once(self):
		self.shadow()
		self.assertEqual(sf.run(SUNDAY_MORNING)["status"], "shadow")
		self.site.mode = "Live"
		base.acquire_lock("scorecard_fill", 600)
		self.assertEqual(sf.run(SUNDAY_MORNING)["status"], "locked")
		self.assertIsNone(self.card())


class TestOrders(World):
	def count(self, rows, column=True):
		for r in rows:
			self.site.add("Sales Invoice", docstatus=1, **r)
		with mock.patch.object(sf.frappe.db, "has_column", lambda dt, col: column, create=True):
			return sf.count_orders(WEEK)

	def test_website_orders_of_the_week_only(self):
		rows = [
			{"posting_date": "2026-11-15", "woo_order_id": "W1"},
			{"posting_date": "2026-11-21", "woo_order_id": "W2"},
			{"posting_date": "2026-11-22", "woo_order_id": "W3"},  # next week
			{"posting_date": "2026-11-16", "woo_order_id": ""},  # a POS sale, not a website order
		]
		self.assertEqual(self.count(rows), 2)

	def test_a_cancelled_invoice_is_not_an_order(self):
		self.site.add("Sales Invoice", docstatus=2, posting_date="2026-11-16", woo_order_id="W9")
		self.assertEqual(self.count([]), 0)

	def test_a_site_without_the_column_leaves_it_to_the_service(self):
		self.assertIsNone(self.count([{"posting_date": "2026-11-16", "woo_order_id": "W1"}], column=False))


if __name__ == "__main__":
	unittest.main()
