"""meta_client rate-limit awareness: header parsing, pause thresholds, should_defer."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import meta_client as mc

NOW = datetime(2026, 10, 21, 12, 0, 0)


class FakeCache:
	def __init__(self):
		self.store = {}

	def get_value(self, key):
		return self.store.get(key)

	def set_value(self, key, value, expires_in_sec=None):
		self.store[key] = value


def hdr(**kw):
	return {k.replace("_", "-"): json.dumps(v) for k, v in kw.items()}


class ParseHeaders(unittest.TestCase):
	def test_app_usage_takes_the_highest_figure(self):
		out = mc.parse_usage_headers(
			{"X-App-Usage": json.dumps({"call_count": 28, "total_cputime": 91, "total_time": 40})}
		)
		self.assertEqual(out["pct"], 91)
		self.assertEqual(out["regain_minutes"], 0)

	def test_business_use_case_usage_and_regain(self):
		buc = {
			"123": [
				{
					"type": "ads_insights",
					"call_count": 10,
					"total_cputime": 5,
					"total_time": 88,
					"estimated_time_to_regain_access": 22,
				}
			],
			"456": [{"call_count": 3, "estimated_time_to_regain_access": 4}],
		}
		out = mc.parse_usage_headers({"X-Business-Use-Case-Usage": json.dumps(buc)})
		self.assertEqual(out["pct"], 88)
		self.assertEqual(out["regain_minutes"], 22)

	def test_ad_account_usage_regain_only_when_hot(self):
		cool = mc.parse_usage_headers(
			{"X-Ad-Account-Usage": json.dumps({"acc_id_util_pct": 9.67, "reset_time_duration": 600})}
		)
		self.assertEqual(cool["pct"], 9.67)
		self.assertEqual(cool["regain_minutes"], 0)
		hot = mc.parse_usage_headers(
			{"X-Ad-Account-Usage": json.dumps({"acc_id_util_pct": 95, "reset_time_duration": 1800})}
		)
		self.assertEqual(hot["regain_minutes"], 30)

	def test_max_over_all_headers(self):
		out = mc.parse_usage_headers(
			{
				"X-App-Usage": json.dumps({"call_count": 20}),
				"X-Ad-Account-Usage": json.dumps({"acc_id_util_pct": 50}),
			}
		)
		self.assertEqual(out["pct"], 50)

	def test_garbage_is_ignored(self):
		cases = (
			{},
			None,
			{"X-App-Usage": "not json"},
			{"X-App-Usage": MagicMock()},
			{"X-Business-Use-Case-Usage": '{"1": "x"}'},
		)
		for headers in cases:
			self.assertEqual(mc.parse_usage_headers(headers)["pct"], 0)


class Thresholds(unittest.TestCase):
	def test_should_pause(self):
		self.assertFalse(mc.should_pause(84.9))
		self.assertTrue(mc.should_pause(85))
		self.assertTrue(mc.should_pause(0, 4))
		self.assertTrue(mc.should_pause(0, "80014"))
		self.assertFalse(mc.should_pause(0, 100))
		self.assertFalse(mc.should_pause(0, 80015))

	def test_rate_codes(self):
		for code in (4, 17, 32, 613, 80000, 80007, 80014, "17"):
			self.assertTrue(mc.is_rate_limit_code(code), code)
		for code in (None, "", "config", 190, 10, 80015):
			self.assertFalse(mc.is_rate_limit_code(code), code)

	def test_pause_floor_is_fifteen_minutes(self):
		self.assertEqual(mc.pause_minutes(0), 15)
		self.assertEqual(mc.pause_minutes(None), 15)
		self.assertEqual(mc.pause_minutes(5), 15)
		self.assertEqual(mc.pause_minutes(40), 40)


class Tracking(unittest.TestCase):
	def setUp(self):
		self.cache = FakeCache()
		fr = MagicMock()
		fr.cache.return_value = self.cache
		self.fr = fr
		patch.object(mc, "frappe", fr).start()
		self.clock = NOW
		patch.object(mc, "now_datetime", lambda: self.clock).start()
		self.addCleanup(patch.stopall)

	def response(self, **headers):
		r = MagicMock()
		r.headers = hdr(**headers)
		return r

	def test_below_threshold_does_not_pause(self):
		mc._track_usage(self.response(X_App_Usage={"call_count": 60}), None)
		self.assertFalse(mc.should_defer("insights"))
		self.assertEqual(mc.usage_snapshot()["usage_pct"], 60)
		self.assertFalse(mc.usage_snapshot()["paused"])

	def test_at_threshold_pauses_for_the_floor(self):
		mc._track_usage(self.response(X_App_Usage={"call_count": 85}), None)
		self.assertTrue(mc.should_defer("insights"))
		self.assertTrue(mc.should_defer("ads"))
		self.assertEqual(mc.paused_until(), NOW + timedelta(minutes=15))

	def test_regain_time_longer_than_floor_wins(self):
		buc = {"1": [{"call_count": 90, "estimated_time_to_regain_access": 45}]}
		mc._track_usage(self.response(X_Business_Use_Case_Usage=buc), None)
		self.assertEqual(mc.paused_until(), NOW + timedelta(minutes=45))

	def test_pause_expires(self):
		mc._track_usage(self.response(X_App_Usage={"call_count": 99}), None)
		self.clock = NOW + timedelta(minutes=16)
		self.assertFalse(mc.should_defer("insights"))
		self.assertIsNone(mc.paused_until())

	def test_rate_limit_error_code_pauses_without_headers(self):
		mc._track_usage(self.response(), mc.MetaAPIError("too many calls", code=17))
		self.assertTrue(mc.should_defer("comments"))
		self.assertEqual(mc.usage_snapshot()["usage_pct"], 100)

	def test_other_error_does_not_pause(self):
		mc._track_usage(self.response(), mc.MetaAPIError("bad token", code=190))
		self.assertFalse(mc.should_defer("insights"))

	def test_publish_is_never_deferred(self):
		mc._track_usage(self.response(X_App_Usage={"call_count": 100}), mc.MetaAPIError("x", code=4))
		self.assertTrue(mc.should_defer("insights"))
		self.assertFalse(mc.should_defer("publish"))
		self.assertFalse(mc.should_defer("Publish"))

	def test_a_shorter_pause_never_shortens_a_longer_one(self):
		buc = {"1": [{"call_count": 90, "estimated_time_to_regain_access": 60}]}
		mc._track_usage(self.response(X_Business_Use_Case_Usage=buc), None)
		mc._track_usage(self.response(X_App_Usage={"call_count": 90}), None)
		self.assertEqual(mc.paused_until(), NOW + timedelta(minutes=60))

	def test_network_failure_learns_nothing(self):
		mc._track_usage(None, mc.MetaAPIError("down", code="network"))
		self.assertEqual(self.cache.store, {})

	def test_tracking_never_raises(self):
		self.fr.cache.side_effect = RuntimeError("redis down")
		mc._track_usage(self.response(X_App_Usage={"call_count": 99}), None)
		self.assertFalse(mc.should_defer("insights"))


class JobGuards(unittest.TestCase):
	def test_insights_pull_due_returns_early_when_deferred(self):
		from jarz_social.services import insights

		with (
			patch.object(insights, "should_defer", return_value=True) as sd,
			patch.object(insights, "due_posts") as due,
		):
			insights.pull_due()
		sd.assert_called_once_with("insights")
		due.assert_not_called()

	def test_comments_poll_returns_early_when_deferred(self):
		from jarz_social.services import comments

		with (
			patch.object(comments, "should_defer", return_value=True),
			patch.object(comments, "_settings") as st,
		):
			out = comments.poll()
		self.assertTrue(out["deferred"])
		st.assert_not_called()


if __name__ == "__main__":
	unittest.main()
