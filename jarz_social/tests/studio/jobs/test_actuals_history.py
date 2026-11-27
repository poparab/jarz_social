"""History cut-off: what went out before the switch is marked history (not ignored), stays out of the unplanned lists,
is never matched, and a post after the cut-off is flagged as usual."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.services.studio import actual_rules, calendar_drift, today_rules
from jarz_social.services.studio.jobs import actuals_pull as ap
from jarz_social.tests.studio.jobs._world import NOW
from jarz_social.tests.studio.jobs.test_actuals_pull import Base, actual, item, post

CUT = datetime(2026, 11, 24, 0, 0)
BEFORE, AFTER = datetime(2026, 11, 20, 12, 0), datetime(2026, 11, 25, 9, 0)


class TestPlan(unittest.TestCase):
	def test_only_open_rows_before_the_cutoff_are_planned(self):
		rows = [
			actual("instagram:1", at=BEFORE),
			actual("instagram:2", at=AFTER),
			actual("instagram:3", at=BEFORE, match="ignored"),
			actual("instagram:4", at=BEFORE, match="hand", post="SP-1"),
			actual("instagram:5", at=BEFORE, match="auto", post="SP-2"),
			actual("instagram:6", at=BEFORE, match="history"),
			actual("instagram:7", at=CUT),  # the cut-off moment itself is after
			actual("facebook:8", "facebook", "8", at=BEFORE),
		]
		self.assertEqual(ap.plan_history(rows, CUT), ["facebook:8", "instagram:1"])

	def test_no_cutoff_plans_nothing(self):
		self.assertEqual(ap.plan_history([actual("instagram:1", at=BEFORE)], None), [])

	def test_a_string_cutoff_and_string_times_work(self):
		self.assertEqual(ap.plan_history([actual("instagram:1", at="2026-11-20 12:00:00")], "2026-11-24 00:00"), ["instagram:1"])


class TestMatching(unittest.TestCase):
	def test_history_is_not_matchable(self):
		a = actual("instagram:1", ext="1", match="history")
		self.assertEqual(ap.match_actuals([a], [post("SP-1", ig_media_id="1")]), [])


class Hist(Base):
	def setUp(self):
		super().setUp()
		self.cutoff = None
		p1 = mock.patch.object(frappe.db, "set_single_value", lambda dt, f, v: setattr(self, "cutoff", v))
		p2 = mock.patch.object(frappe.db, "get_single_value", lambda dt, f: self.cutoff)
		for p in (p1, p2):
			p.start()
			self.addCleanup(p.stop)

	def seed(self):
		for name, ext, at, kw in (
			("instagram:1", "1", BEFORE, {}),
			("instagram:2", "2", AFTER, {}),
			("instagram:3", "3", BEFORE, {"match": "ignored"}),
			("instagram:4", "4", BEFORE, {"match": "hand", "post": "SP-1"}),
			("facebook:5", "5", BEFORE, {"platform": "facebook"}),
			("facebook:6", "6", AFTER, {"platform": "facebook"}),
		):
			self.site.add("Studio Actual", **{**actual(name, ext=ext, at=at), **kw})


class TestMarkHistory(Hist):
	def test_marks_open_old_rows_stores_the_cutoff_and_leaves_decisions_alone(self):
		self.seed()
		out = ap.mark_history(CUT)
		self.assertEqual((out["marked"], out["names"]), (2, ["facebook:5", "instagram:1"]))
		self.assertEqual(self.cutoff, CUT)
		match = {r["name"]: r.get("match") for r in self.site.rows("Studio Actual")}
		self.assertEqual(match, {"instagram:1": "history", "instagram:2": "", "instagram:3": "ignored", "instagram:4": "hand", "facebook:5": "history", "facebook:6": ""})

	def test_a_second_call_changes_nothing(self):
		self.seed()
		ap.mark_history(CUT)
		before = [dict(r) for r in self.site.rows("Studio Actual")]
		self.assertEqual(ap.mark_history(CUT)["marked"], 0)
		self.assertEqual([dict(r) for r in self.site.rows("Studio Actual")], before)

	def test_a_bad_time_is_refused(self):
		with self.assertRaises(ValueError):
			ap.mark_history("soon")


class TestPullAfterTheCutoff(Hist):
	def test_an_old_post_fetched_after_the_switch_becomes_history_but_a_new_one_is_flagged(self):
		self.cutoff = CUT
		self.pull([item("1", at=BEFORE), item("2", at=AFTER)])
		self.assertEqual(self.row("instagram:1").get("match"), "history")
		self.assertFalse(self.row("instagram:2").get("match"))

	def test_an_old_post_with_a_post_that_holds_its_id_is_linked_first(self):
		self.cutoff = CUT
		self.site.add("Social Post", name="SP-1", status="Published", ig_media_id="1", studio_channel="Feed reel", caption="x", published_at=BEFORE)
		self.pull([item("1", at=BEFORE)])
		r = self.row("instagram:1")
		self.assertEqual((r["post"], r["match"]), ("SP-1", "auto"))

	def test_an_open_actual_older_than_the_window_is_still_linked_by_id(self):
		old = NOW - timedelta(days=90)
		self.site.add("Studio Actual", **actual("instagram:9", ext="9", at=old))
		self.site.add("Social Post", name="SP-9", status="Published", ig_media_id="9", studio_channel="Feed reel", caption="x", published_at=old)
		self.pull([])
		self.assertEqual((self.row("instagram:9")["post"], self.row("instagram:9")["match"]), ("SP-9", "auto"))


class TestListsExcludeHistory(unittest.TestCase):
	def test_the_unplanned_predicate(self):
		self.assertTrue(actual_rules.is_unplanned(actual("instagram:1")))
		self.assertFalse(actual_rules.is_unplanned(actual("instagram:1", match="history")))
		self.assertFalse(actual_rules.is_unplanned(actual("instagram:1", match="ignored")))
		self.assertFalse(actual_rules.is_unplanned(actual("instagram:1", post="SP-1", match="hand")))
		self.assertFalse(actual_rules.is_unplanned(actual("facebook:1", "facebook")))  # Facebook posting is off

	def test_today_lists_only_the_flagged_ones(self):
		rows = [
			{**actual("instagram:1", at=AFTER), "kind": "reel"},
			{**actual("instagram:2", at=AFTER), "match": "history"},
			{**actual("instagram:3", at=AFTER), "match": "ignored"},
			{**actual("facebook:4", "facebook", "4", at=AFTER)},
		]
		c = SimpleNamespace(now=NOW, f={"actuals": rows}, rule=lambda k: 14, thumb=lambda d, n: None)
		lines = list(today_rules._actuals(c))
		self.assertEqual(len(lines), 1)
		self.assertIn("instagram:1", repr(lines[0]))

	def test_the_drift_list_excludes_history_and_facebook(self):
		rows = [
			actual("instagram:1", at=AFTER),
			actual("instagram:2", at=AFTER, match="history"),
			actual("facebook:3", "facebook", "3", at=AFTER),
		]
		found = calendar_drift.classify([], rows, [], {}, NOW, 7, 30, 60)
		self.assertEqual([a["name"] for a in found["unplanned"]], ["instagram:1"])


if __name__ == "__main__":
	unittest.main()
