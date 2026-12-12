"""pieces.paid_view (API_CONTRACT 1.13): Paid mode, the creatives for ads in four groups. Wednesday 25 November 2026."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.api.studio import pieces
from jarz_social.services.studio import paid_view as svc
from jarz_social.tests.studio._paid_world import PaidCase
from jarz_social.tests.studio._querycount import QueryCounter
from jarz_social.tests.studio.contract import assert_matches_shape, load_fixture

WIN, TEST = "WIN – scale", "TEST – creative rounds"


class TestPure(unittest.TestCase):
	def test_the_first_group_that_fits(self):
		c = lambda **k: svc.classify(**{"week_spend": 0, "period_spend": 0, "verdict": None, "stage": "Approved", "paid_use": True, **k})  # noqa: E731
		self.assertEqual(c(week_spend=5, verdict="FIX"), "in_ads")
		self.assertEqual(c(period_spend=5, verdict="RUN"), "ran_before")
		self.assertEqual(c(verdict="FIX", stage="To edit"), "needs_fix")
		self.assertEqual(c(verdict="RUN"), "ready")
		self.assertEqual(c(verdict="RUN", stage="In review"), None)  # Approved or later
		self.assertEqual(c(verdict="RUN", paid_use=False), None)  # not used for paid
		self.assertEqual(c(verdict="RUN", paid_use=False, period_spend=1), "ran_before")  # it did run
		self.assertEqual(c(verdict=None), None)
		self.assertEqual(c(verdict="RUN", stage="Read"), "ready")  # Read still counts
		self.assertEqual(c(verdict="DROP"), "needs_fix")
		self.assertEqual(c(verdict="BLOCKED", stage="Posted"), "needs_fix")
		self.assertEqual(c(verdict="DROP", stage="In review"), None)  # only FIX shows before approval
		self.assertEqual(c(verdict="RUN", ad_decision="refused"), None)
		self.assertEqual(c(verdict="FIX", ad_decision="edit_asked"), None)

	def test_use_that_includes_paid(self):
		for use in ("Feed + paid", "Trial + paid", "Paid only"):
			self.assertTrue(svc.uses_paid(use), use)
		for use in ("Feed only", "Trial only", "Stories only", None, ""):
			self.assertFalse(svc.uses_paid(use), use)

	def test_the_fixture_matches_its_shape(self):
		assert_matches_shape(load_fixture("pieces.paid_view"), "pieces.paid_view")


class ViewCase(PaidCase):
	def setUp(self):
		super().setUp()
		for target in ("jarz_social.services.studio.paid_view.today_cairo", "jarz_social.services.studio.paid_results.today_cairo"):
			p = mock.patch(target, lambda: date(2026, 11, 25))
			p.start()
			self.addCleanup(p.stop)
		self.n = 0

	def piece(self, name, verdict=None, stage="Approved", use="Feed + paid", fmt="static", **kw):
		s = self.site
		version = f"{name}-v1"
		s.add("Studio Piece", name=name, title=f"Piece {name}", format=fmt, use=use, stage=stage, archived=0, current_version=version,
			assignee="kareem", modified=datetime(2026, 11, 24, 8, self.n % 60), **kw)  # fmt: skip
		s.add("Studio Version", name=version, piece=name, version_no=1, kind="static", is_current=1, rating_open=1, hidden=0, locked=0,
			ready_for_ads=0, creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 24))  # fmt: skip
		if verdict:
			s.add("Studio Verdict", name=f"VRD-{name}", piece=name, version=version, phase="final", verdict=verdict, sell=4, pct=80,
				stale=0, judged_on=date(2026, 11, 24), creation=datetime(2026, 11, 24, 9, self.n % 60))  # fmt: skip
		self.n += 1
		return name

	def ad(self, sad, piece, campaign, days, **kw):
		"""A Meta ad of ``piece`` with one daily row per (day, spend, purchases)."""
		row = {"ad_id": sad, "ad_name": f"ad-{sad}", "campaign_name": campaign, "effective_status": "ACTIVE", "campaign_status": "ACTIVE",
			"studio_piece": piece, "piece_match": "Map", "spend": 0, "purchases": 0, "purchase_value": 0}  # fmt: skip
		row.update(kw)
		self.site.add("Social Ad", name=sad, **row)
		for day, spend, purchases in days:
			self.daily(sad, day, spend, purchases)

	def view(self, **kw):
		out = self.call(pieces.paid_view, **kw)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "pieces.paid_view")
		return out

	def ids(self, group):
		return [i["piece"]["id"] for i in group["items"]]


class TestGroups(ViewCase):
	def setUp(self):
		super().setUp()
		self.piece("P-READY", "RUN")
		self.piece("P-INADS", "RUN", stage="Read")
		self.piece("P-RAN", "RUN", stage="Read", use="Trial + paid", fmt="trial")
		self.piece("P-SCALED", "RUN", stage="Read")
		self.piece("P-FIX", "FIX", stage="To edit", use="Paid only")
		self.piece("P-FEED", "RUN", use="Feed only")  # not used for paid
		self.piece("P-REJ", "RUN", stage="Rejected", rejected_reason="never")
		self.piece("P-STORY", "RUN", stage="Approved", use="Stories only", fmt="story")
		self.piece("P-PARKED", "RUN", parked="Waits")
		self.piece("P-REVIEW", "RUN", stage="In review")
		self.piece("P-NOVERDICT", None)
		self.ad("A1", "P-INADS", TEST, [(date(2026, 11, 24), 400, 4), (date(2026, 11, 22), 300, 3), (date(2026, 11, 10), 900, 1)])
		self.ad("A1b", "P-INADS", TEST, [(date(2026, 11, 25), 100, 0)])
		self.ad("A2", "P-RAN", TEST, [(date(2026, 11, 10), 500, 2)], effective_status="PAUSED")
		self.ad("A3", "P-SCALED", WIN, [(date(2026, 11, 12), 1000, 6)], effective_status="PAUSED")
		self.ad("A4", "P-REJ", TEST, [(date(2026, 11, 24), 50, 0)])  # history only: never listed

	def test_the_four_groups(self):
		out = self.view()
		self.assertEqual(self.ids(out["ready"]), ["P-READY"])
		self.assertEqual(self.ids(out["in_ads"]), ["P-INADS"])
		self.assertEqual(sorted(self.ids(out["ran_before"])), ["P-RAN", "P-SCALED"])
		self.assertEqual(self.ids(out["needs_fix"]), ["P-FIX"])
		self.assertEqual([out[g]["count"] for g in ("ready", "in_ads", "ran_before", "needs_fix")], [1, 1, 2, 1])
		self.assertEqual((out["since"], out["week_start"], out["until"]), ("2026-11-01", "2026-11-19", "2026-11-25"))

	def test_the_cases_of_the_for_ads_rule(self):
		self.piece("P-READ", "RUN", stage="Read")
		self.piece("P-DROP", "DROP", stage="Posted")
		self.piece("P-REFUSED", "RUN", ad_decision="refused")
		s = self.site
		# approved by its stage: the current version (v2) has no review stamp and no verdict of its own; v1 was judged RUN
		self.piece("P-UNSTAMPED", "RUN")
		s.add("Studio Version", name="P-UNSTAMPED-v2", piece="P-UNSTAMPED", version_no=2, kind="static", is_current=1, rating_open=1, hidden=0,
			locked=0, ready_for_ads=0, creation=datetime(2026, 11, 23), modified=datetime(2026, 11, 24))  # fmt: skip
		s.row("Studio Piece", "P-UNSTAMPED")["current_version"] = "P-UNSTAMPED-v2"
		out = self.view()
		self.assertEqual(sorted(self.ids(out["ready"])), ["P-READ", "P-READY", "P-UNSTAMPED"])
		self.assertEqual(sorted(self.ids(out["needs_fix"])), ["P-DROP", "P-FIX"])
		for g in out:
			if isinstance(out[g], dict) and "items" in out[g]:
				self.assertNotIn("P-REFUSED", self.ids(out[g]))
		self.assertIn("P-INADS", self.ids(out["in_ads"]))  # in ads is in no other group
		self.assertNotIn("P-INADS", self.ids(out["ready"]))

	def test_in_ads_carries_the_7_day_figures_over_both_ads(self):
		item = self.view()["in_ads"]["items"][0]
		self.assertEqual(item["ads"], 2)
		self.assertEqual(item["figures"], {"spend": 800, "purchases": 7, "purchase_value": 2100, "cpa": 114, "roas": 2.62})
		self.assertEqual(item["last_spend"], "2026-11-25")
		self.assertIsNone(item["outcome"])

	def test_ran_before_carries_the_totals_and_the_outcome(self):
		items = {i["piece"]["id"]: i for i in self.view()["ran_before"]["items"]}
		self.assertEqual((items["P-RAN"]["outcome"], items["P-RAN"]["figures"]["spend"], items["P-RAN"]["last_spend"]), ("stopped", 500, "2026-11-10"))
		self.assertEqual(items["P-SCALED"]["outcome"], "scaled")  # in the WIN campaign
		self.assertEqual(self.view()["ran_before"]["items"][0]["piece"]["id"], "P-SCALED")  # most spend first

	def test_rejected_stories_parked_unjudged_and_not_for_paid_are_never_listed(self):
		out = self.view()
		listed = {i for g in ("ready", "in_ads", "ran_before", "needs_fix") for i in self.ids(out[g])}
		for gone in ("P-REJ", "P-STORY", "P-PARKED", "P-REVIEW", "P-NOVERDICT", "P-FEED"):
			self.assertNotIn(gone, listed)

	def test_the_lead_and_the_founder_read_it_a_creator_does_not(self):
		self.login("ali")
		self.assertIsNotNone(self.call(pieces.paid_view))
		self.login("kareem")
		self.refused("NOT_PERMITTED", pieces.paid_view)

	def add_many(self, start, n):
		for i in range(start, start + n):
			self.piece(f"X{i}", "RUN" if i % 2 else "FIX", use="Feed + paid")
			self.ad(f"XA{i}", f"X{i}", TEST, [(date(2026, 11, 24), 10, 1)] if i % 3 == 0 else [(date(2026, 11, 8), 10, 1)])

	def test_the_read_count_is_flat(self):
		"""The number of reads depends on the tables read, not on how many pieces or ads there are."""
		self.add_many(0, 20)
		self.view()  # the first call also reads the rule table once
		with QueryCounter() as small:
			self.view()
		self.add_many(20, 150)
		with QueryCounter() as large:
			out = self.view()
		self.assertEqual(small.n, large.n)
		self.assertLessEqual(large.n, 30)
		self.assertGreater(out["in_ads"]["count"], 10)
