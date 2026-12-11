"""One definition of "a planned hand post is ready for its poster" (``post_rules.hand_post_ready``): the hand-poster's list
(``calendar_drift._ready``), the Today line (``today_rules._hand_ready``) and the reminders and notification of
``hand_check`` (``hand.reminders``) answer the same for every status, mode, channel and review outcome."""

import itertools
import unittest
from unittest import mock
from datetime import datetime, timedelta

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import calendar_drift, post_rules, today_rules
from jarz_social.services.studio.publish import hand

NOW = datetime(2026, 12, 1, 12, 0)
SLOT = NOW - timedelta(minutes=5)


class _Ctx:
	now = NOW

	def __init__(self, outcome):
		self.outcome = outcome

	def rule(self, key):
		return 60

	def version_of_post(self, post):
		return {"review_outcome": self.outcome}


class TestAgreement(unittest.TestCase):
	def test_every_combination(self):
		statuses = ("Draft", "Checked", "Scheduled", "Failed", "Published", "Cancelled")
		modes, channels = ("By hand", "By system"), ("Feed static", "Feed carousel", "Story", "Feed reel")
		for status, mode, channel, outcome in itertools.product(statuses, modes, channels, (None, "Approved", "Fix")):
			row = {"name": "P", "status": status, "posting_mode": mode, "studio_channel": channel, "studio_version": "V", "slot_time": SLOT}
			want = post_rules.hand_post_ready(status=status, posting_mode=mode, studio_channel=channel, review_outcome=outcome)
			label = (status, mode, channel, outcome)
			self.assertEqual(calendar_drift._ready(row, {"V": {"review_outcome": outcome}}), want, label)
			self.assertEqual(today_rules._hand_ready(_Ctx(outcome), row, SLOT), want, label)
			self.assertEqual(bool(hand.reminders([row], [], SLOT, 2, 24, {"V": outcome})), want, label)

	def test_the_time_rule_for_a_story_and_a_static(self):
		slot = datetime(2026, 12, 1, 18, 0)
		cases = [  # (channel, now, due with the 60 min lead of the list and the line)
			("Story", slot - timedelta(hours=2), False),
			("Story", slot - timedelta(minutes=30), True),
			("Story", slot + timedelta(hours=3), True),
			("Story", datetime(2026, 12, 1, 23, 59), True),
			("Story", datetime(2026, 12, 2, 0, 30), False),
			("Feed static", slot - timedelta(hours=2), False),
			("Feed static", slot - timedelta(minutes=30), True),
			("Feed static", slot + timedelta(days=2), True),
			("Feed carousel", slot + timedelta(days=9), True),
		]
		for channel, now, due in cases:
			row = {"name": "P", "status": "Scheduled", "posting_mode": "By hand", "studio_channel": channel, "studio_version": "V", "slot_time": slot}
			ctx = _Ctx(None)
			ctx.now = now
			label = (channel, now)
			self.assertEqual(post_rules.hand_post_due(studio_channel=channel, slot_time=slot, now=now, lead_min=60), due, label)
			self.assertEqual(today_rules._hand_ready(ctx, row, slot), due, label)
			with mock.patch.object(calendar_drift, "get_rule", return_value=60):
				self.assertEqual(calendar_drift._ready(row, {}) and calendar_drift._due(row, now), due, label)
			# reminders have no lead: from the slot, a story only on its own day, a static until hand_remind_until_h
			remind = bool(hand.reminders([row], [], now, 2, 24 * 30, {}, feed_rules=False))
			self.assertEqual(remind, due and now >= slot, label)

	def test_a_story_after_its_day_is_not_ready_but_the_same_story_is_missing_in_drift(self):
		slot = datetime(2026, 12, 1, 18, 0)
		now = datetime(2026, 12, 2, 0, 30)
		row = {"name": "P", "studio_channel": "Story", "status": "Scheduled", "slot_time": slot, "posting_mode": "By hand"}
		found = calendar_drift.classify([row], [], {}, {}, now, 7, 180, 60)
		self.assertEqual([r["name"] for _d, _s, r in found["missing"]], ["P"])
		self.assertFalse(post_rules.hand_post_due(studio_channel="Story", slot_time=slot, now=now, lead_min=60))

	def test_the_list_and_the_line_add_only_the_lead_time(self):
		row = {"status": "Scheduled", "posting_mode": "By hand", "studio_channel": "Feed static", "studio_version": "V"}
		self.assertTrue(today_rules._hand_ready(_Ctx(None), row, NOW + timedelta(minutes=60)))
		self.assertFalse(today_rules._hand_ready(_Ctx(None), row, NOW + timedelta(minutes=61)))

	def test_a_draft_is_planned_but_not_ready(self):
		self.assertIn("Draft", post_rules.PLANNED_STATES)
		self.assertFalse(post_rules.hand_post_ready(status="Draft", posting_mode="By hand", studio_channel="Feed static", review_outcome="Approved"))


if __name__ == "__main__":
	unittest.main()
