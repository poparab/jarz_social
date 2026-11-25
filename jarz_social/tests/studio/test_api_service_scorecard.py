"""``service.scorecard_set`` (contract v1.1): the measured numbers a server job cannot read."""

from __future__ import annotations

import unittest
from datetime import date

from jarz_social.api.studio import service
from jarz_social.services.studio import scorecard as rules
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

WEEK = "2026-11-15"  # a Sunday


class TestScorecardSet(ServiceBase):
	def setUp(self):
		super().setUp()
		self.site.validators["Studio Scorecard"] = lambda d: setattr(d, "name", rules.name_for(d.week_start)) if not d.name else None

	def set(self, values, week=WEEK, **kw):
		return self.call(service.scorecard_set, week_start=week, values=values, **kw)

	def card(self):
		return self.site.row("Studio Scorecard", "SC-" + WEEK)

	def test_it_creates_the_week_filling_and_stores_the_numbers(self):
		out = self.set({"tagged_order_share": 82.5, "cost_per_new_customer": 280, "whatsapp_first_reply_min": 11, "gate_pixel": True})
		assert_matches_shape(out, "service.scorecard_set")
		c = self.card()
		self.assertEqual((c["status"], c["tagged_order_share"], c["cost_per_new_customer"], c["gate_pixel"]), ("Filling", 82.5, 280.0, 1))
		self.assertEqual(c["week_end"], date(2026, 11, 21))

	def test_the_gates_set_the_weeks_held(self):
		prev = {g: 1 for g in ("gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp")}
		self.site.add("Studio Scorecard", name="SC-2026-11-08", week_start=date(2026, 11, 8), week_end=date(2026, 11, 14), status="Reviewed", **prev)
		self.set({g: True for g in prev})
		self.assertEqual(self.card()["gates_held_weeks"], 2)
		self.set({"gate_whatsapp": False})
		self.assertEqual(self.card()["gates_held_weeks"], 0)

	def test_null_clears_a_number_and_a_repeat_changes_nothing_more(self):
		self.set({"orders": 400})
		self.set({"orders": None})
		self.assertIsNone(self.card()["orders"])
		self.assertEqual(len(self.site.rows("Studio Scorecard")), 1)

	def test_a_reviewed_week_is_refused(self):
		self.site.add("Studio Scorecard", name="SC-" + WEEK, week_start=date(2026, 11, 15), week_end=date(2026, 11, 21), status="Reviewed")
		self.assertIsNone(self.set({"orders": 1}))
		self.assertFails("VALIDATION", 422, "week_start")

	def test_bad_input_is_refused(self):
		for week, values, field in (
			(WEEK, None, "values"),
			(WEEK, {}, "values"),
			(WEEK, {"ad_spend": 5}, "values"),
			(WEEK, {"tagged_order_share": 140}, "tagged_order_share"),
			(WEEK, {"orders": -1}, "orders"),
			(WEEK, {"orders": 2.5}, "orders"),
			(WEEK, {"orders": "many"}, "orders"),
			(WEEK, {"gate_pixel": "yes"}, "gate_pixel"),
			("2026-11-16", {"orders": 1}, "week_start"),
			(None, {"orders": 1}, "week_start"),
		):
			with self.subTest(values=values, week=week):
				self.assertIsNone(self.set(values, week))
				self.assertFails("VALIDATION", 422, field)

	def test_people_and_shadow_are_refused(self):
		self.person("abdelrahman")
		self.assertIsNone(self.set({"orders": 1}))
		self.assertFails("NOT_PERMITTED", 403)
		self.shadow()
		self.assertIsNone(self.set({"orders": 1}))
		self.assertFails("SHADOW_MODE")


if __name__ == "__main__":
	unittest.main()
