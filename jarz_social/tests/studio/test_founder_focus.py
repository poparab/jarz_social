"""Founder focus (API_CONTRACT 1.8): paid action is the Lead's. Paid writes are open to Founder and Lead, paid
actions and Today lines and the ``paid_due`` notification go to the Lead, the Founder reads results."""

from __future__ import annotations

import unittest

from jarz_social.api.studio import paid, roles
from jarz_social.services.studio import settings_api, today_rules
from jarz_social.services.studio.wire import actions


class TestPaidRoles(unittest.TestCase):
	def test_every_paid_write_is_open_to_founder_and_lead_and_refuses_the_rest(self):
		for name in ("round_set", "ad_set_state", "queue_add", "queue_remove", "queue_reorder"):
			fn = getattr(paid, name)
			self.assertEqual(set(fn.studio_roles), set(roles.LEAD_UP), name)

	def test_reads_stay_founder_and_lead(self):
		for name in ("overview", "round_get"):
			self.assertTrue(set(roles.LEAD_UP) <= set(getattr(paid, name).studio_roles), name)


class TestActionsAndNotes(unittest.TestCase):
	def test_paid_actions_are_the_leads(self):
		ad = {"state": "Queued"}
		self.assertEqual(actions.actions_for("Ad", ["Studio Marketing Lead"], ad), ["set_state", "queue_remove"])
		self.assertEqual(actions.actions_for("Ad", ["Studio Founder"], ad), [])
		self.assertEqual(actions.actions_for("Round", ["Studio Founder"], {}), [])
		self.assertEqual(actions.actions_for("QueueItem", ["Studio Founder"], {}), [])

	def test_paid_job_signals_resolve_only_for_the_lead(self):
		sig = {"src": "jobs-paid", "resolved": 0}
		self.assertEqual(actions.actions_for("Signal", ["Studio Marketing Lead"], sig), ["resolve"])
		self.assertEqual(actions.actions_for("Signal", ["Studio Founder"], sig), [])

	def test_the_paid_due_notification_is_the_leads(self):
		self.assertNotIn("paid_due", settings_api.EVENTS_BY_ROLE["Founder"])
		self.assertIn("paid_due", settings_api.EVENTS_BY_ROLE["Marketing Lead"])

	def test_the_founder_has_no_ads_due_block(self):
		self.assertNotIn("ads_due", today_rules.ROLE_ORDER[today_rules.FOUNDER])
		self.assertIn("ads_due", today_rules.ROLE_ORDER[today_rules.LEAD])


if __name__ == "__main__":
	unittest.main()
