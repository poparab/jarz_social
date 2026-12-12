"""Restructure C, Drop 1 (API_CONTRACT 1.14): the derived fields as pure rules (no site)."""

from __future__ import annotations

import unittest
from datetime import date

from jarz_social.services.studio import derived, session
from jarz_social.services.studio.derived import USAGE_KEYS, is_parked_for_rating, piece_is_mine, usage_flags, use_lane, waiting_for

TODAY = date(2026, 11, 25)


def flags(**kw):
	base = {"stage": "Approved", "use": "Feed + paid", "post_statuses": [], "approved_on": date(2026, 11, 20), "today": TODAY, "verdict": "RUN"}
	base.update(kw)
	return usage_flags(**base)


class TestLane(unittest.TestCase):
	def test_every_use_has_a_lane(self):
		self.assertEqual(
			{u: use_lane(u) for u in ("Feed only", "Trial only", "Stories only", "Paid only", "Feed + paid", "Trial + paid")},
			{"Feed only": "organic", "Trial only": "organic", "Stories only": "organic", "Paid only": "paid", "Feed + paid": "both", "Trial + paid": "both"},
		)

	def test_no_use_no_lane(self):
		self.assertIsNone(use_lane(None))
		self.assertIsNone(use_lane(""))
		self.assertIsNone(use_lane("Something else"))


class TestWaitingFor(unittest.TestCase):
	def test_the_founder_waits_on_a_current_version_in_review_without_an_outcome(self):
		self.assertEqual(waiting_for("In review", None, True), "founder")
		self.assertEqual(waiting_for("In review", "", True), "founder")

	def test_a_piece_sent_back_waits_on_the_creator(self):
		self.assertEqual(waiting_for("To edit", "Fix", True), "creator")

	def test_nothing_else_waits_on_anyone(self):
		for stage, outcome in (("In review", "Approved"), ("In review", "Fix"), ("To edit", None), ("To edit", "Approved"), ("Approved", None), ("Posted", None), ("Rejected", None), ("Idea", None)):
			self.assertIsNone(waiting_for(stage, outcome, True), (stage, outcome))

	def test_an_old_version_waits_on_nobody(self):
		self.assertIsNone(waiting_for("In review", None, False))
		self.assertIsNone(waiting_for("To edit", "Fix", False))

	def test_ali_is_reserved_and_never_produced(self):
		self.assertIn("ali", derived.WAITING_FOR)
		for stage in ("Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read"):
			for outcome in (None, "Approved", "Fix"):
				self.assertNotEqual(waiting_for(stage, outcome, True), "ali")


class TestUsageFlags(unittest.TestCase):
	def test_all_six_keys_are_always_there(self):
		self.assertEqual(tuple(flags()["flags"]), USAGE_KEYS)

	def test_posted(self):
		self.assertTrue(flags(post_statuses=["Published"])["flags"]["posted"])
		for status in ("Draft", "Checked", "Scheduled", "Publishing", "Failed"):
			self.assertFalse(flags(post_statuses=[status])["flags"]["posted"], status)

	def test_scheduled_means_approved_to_go_out(self):
		for status in ("Scheduled", "Publishing"):
			self.assertTrue(flags(post_statuses=[status])["flags"]["scheduled"], status)
		for status in ("Draft", "Checked", "Failed", "Published"):
			self.assertFalse(flags(post_statuses=[status])["flags"]["scheduled"], status)

	def test_a_piece_can_be_posted_and_scheduled_and_in_ads(self):
		out = flags(stage="Posted", post_statuses=["Published", "Scheduled"], week_spend=10)["flags"]
		self.assertTrue(out["posted"] and out["scheduled"] and out["in_ads"])

	def test_in_ads_is_the_last_7_days_and_ran_before_is_older_spend_only(self):
		self.assertEqual(
			(flags(week_spend=5, period_spend=9)["flags"]["in_ads"], flags(week_spend=5, period_spend=9)["flags"]["ran_before"]), (True, False)
		)
		self.assertEqual(
			(flags(period_spend=9)["flags"]["in_ads"], flags(period_spend=9)["flags"]["ran_before"]), (False, True)
		)
		self.assertFalse(flags()["flags"]["ran_before"])

	def test_ready_is_approved_or_later_paid_run_and_never_in_an_ad(self):
		self.assertTrue(flags()["flags"]["ready"])
		for stage in ("Approved", "Scheduled", "Posted", "Read"):  # a piece is approved by its stage
			self.assertTrue(flags(stage=stage)["flags"]["ready"], stage)
		for kw in ({"week_spend": 1}, {"period_spend": 1}, {"verdict": "FIX"}, {"verdict": "DROP"}, {"verdict": "BLOCKED"}, {"verdict": None}):
			self.assertFalse(flags(**kw)["flags"]["ready"], kw)

	def test_a_piece_already_on_the_feed_is_still_ready(self):
		for kw in ({"post_statuses": ["Published"]}, {"post_statuses": ["Scheduled"]}):
			self.assertTrue(flags(stage="Posted", **kw)["flags"]["ready"], kw)

	def test_ready_needs_a_paid_use(self):
		for use in ("Stories only", "Feed only", "Trial only", None):
			self.assertFalse(flags(use=use)["flags"]["ready"], use)
		for use in ("Feed + paid", "Trial + paid", "Paid only"):
			self.assertTrue(flags(use=use)["flags"]["ready"], use)

	def test_ready_is_only_approved_or_later(self):
		for stage in ("In review", "To edit", "Rejected", "Idea", "Script", "To shoot"):
			self.assertFalse(flags(stage=stage)["flags"]["ready"], stage)

	def test_a_refused_or_parked_piece_is_not_ready(self):
		for kw in ({"ad_decision": "refused"}, {"ad_decision": "edit_asked"}, {"parked": "Waits"}):
			self.assertFalse(flags(**kw)["flags"]["ready"], kw)
		self.assertTrue(flags(ad_decision="taken")["flags"]["ready"])

	def test_a_piece_that_ran_before_is_not_ready(self):
		out = flags(period_spend=50)["flags"]
		self.assertTrue(out["ran_before"] and not out["ready"])

	def test_not_used_after_more_than_14_days(self):
		self.assertFalse(flags(approved_on=date(2026, 11, 11))["flags"]["not_used"])  # exactly 14 days
		self.assertTrue(flags(approved_on=date(2026, 11, 10))["flags"]["not_used"])  # 15 days
		self.assertTrue(flags(approved_on=date(2026, 11, 20), not_used_days=3)["flags"]["not_used"])  # the rule value counts

	def test_not_used_is_never_for_a_piece_that_was_used(self):
		old = date(2026, 1, 1)
		for kw in ({"post_statuses": ["Published"]}, {"post_statuses": ["Scheduled"]}, {"week_spend": 1}, {"period_spend": 1}):
			self.assertFalse(flags(approved_on=old, **kw)["flags"]["not_used"], kw)

	def test_not_used_is_only_a_piece_still_at_approved(self):
		self.assertFalse(flags(stage="Posted", approved_on=date(2026, 1, 1))["flags"]["not_used"])
		self.assertFalse(flags(approved_on=date(2026, 1, 1), verdict="FIX")["flags"]["not_used"])

	def test_not_used_needs_a_known_approval_day(self):
		self.assertFalse(flags(approved_on=None)["flags"]["not_used"])
		self.assertTrue(flags(approved_on=None)["flags"]["ready"])

	def test_a_rejected_piece_is_neither_ready_nor_not_used(self):
		out = flags(stage="Rejected", approved_on=date(2026, 1, 1))
		self.assertFalse(out["flags"]["ready"] or out["flags"]["not_used"])
		self.assertIsNone(out["unused_since"])

	def test_unused_since_is_the_approval_day_while_ready(self):
		self.assertEqual(flags()["unused_since"], date(2026, 11, 20))
		self.assertEqual(flags(approved_on="2026-11-02T10:00:00")["unused_since"], date(2026, 11, 2))
		self.assertIsNone(flags(post_statuses=["Published"], stage="Posted")["unused_since"])
		self.assertIsNone(flags(stage="In review")["unused_since"])
		self.assertIsNone(flags(verdict="FIX")["unused_since"])


class TestRateParking(unittest.TestCase):
	def test_older_than_60_days_is_parked(self):
		self.assertTrue(is_parked_for_rating("2026-09-25", TODAY))  # 61 days
		self.assertFalse(is_parked_for_rating("2026-09-26", TODAY))  # 60 days
		self.assertFalse(is_parked_for_rating("2026-11-20 10:00:00", TODAY))
		self.assertTrue(is_parked_for_rating("2026-11-01", TODAY, days=10))
		self.assertFalse(is_parked_for_rating(None, TODAY))


class TestOwnership(unittest.TestCase):
	def test_the_rule_of_the_today_lines(self):
		self.assertTrue(piece_is_mine({"assignee": "kareem"}, "kareem"))
		self.assertFalse(piece_is_mine({"assignee": "ali"}, "kareem", creator=True))  # assigned to someone else wins
		self.assertTrue(piece_is_mine({"assignee": None, "assignee_team": "creators"}, "kareem", creator=True))
		self.assertFalse(piece_is_mine({"assignee": None, "assignee_team": "creators"}, "ali"))
		self.assertTrue(piece_is_mine({"assignee": None, "format": "story"}, "reem", story=True))
		self.assertFalse(piece_is_mine({"assignee": None, "format": "reel"}, "reem", story=True))


class TestFeatures(unittest.TestCase):
	F, L, C, S = "Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead"

	def test_off_by_default_for_everyone(self):
		for setting in (None, "", "off", "garbage"):
			for roles in ([self.F], [self.L], [self.C]):
				self.assertEqual(session.features_for(roles, setting), [], (setting, roles))

	def test_founder_only(self):
		self.assertEqual(session.features_for([self.F], "founder only"), ["studio_restructure"])
		self.assertEqual(session.features_for(["System Manager"], "founder only"), ["studio_restructure"])
		for roles in ([self.L], [self.C], [self.S]):
			self.assertEqual(session.features_for(roles, "founder only"), [])

	def test_everyone_means_the_four_people(self):
		for roles in ([self.F], [self.L], [self.C], [self.S]):
			self.assertEqual(session.features_for(roles, "everyone"), ["studio_restructure"])
		self.assertEqual(session.features_for(["Studio Service"], "everyone"), [])
		self.assertEqual(session.features_for([], "everyone"), [])


if __name__ == "__main__":
	unittest.main()
