"""Ad-fatigue detection and the newly-fatigued-only alerting. No site needed."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import ads_insights, fatigue

END = date(2026, 10, 20)


def day(offset, **kw):
	"""A daily row `offset` days before END (0 = END)."""
	base = {
		"ad_id": "A1",
		"date": (END - timedelta(days=offset)).isoformat(),
		"spend": 100.0,
		"impressions": 1000,
		"reach": 400,
		"frequency": 3.0,
		"clicks": 20,
		"link_clicks": 20,
		"purchases": 0,
		"messaging_conversations": 0,
	}
	return {**base, **kw}


def series(recent=None, base=None, recent_days=3, baseline_days=7):
	rows = [day(i, **(recent or {})) for i in range(recent_days)]
	rows += [day(i, **(base or {})) for i in range(recent_days, recent_days + baseline_days)]
	return rows


class DetectTests(unittest.TestCase):
	def test_ctr_drop_flags_with_numbers(self):
		rows = series(recent={"link_clicks": 11, "clicks": 11}, base={"link_clicks": 19, "clicks": 19})
		flag, reason = fatigue.detect(rows)
		self.assertTrue(flag)
		self.assertIn("Link CTR 1.9% → 1.1% (-42%)", reason)
		self.assertIn("frequency 3.0", reason)
		self.assertIn("last 3 days: 300 EGP", reason)

	def test_not_enough_data(self):
		self.assertEqual(fatigue.detect([]), (False, ""))
		only_recent = [day(i, link_clicks=1, clicks=1) for i in range(3)]
		self.assertEqual(fatigue.detect(only_recent), (False, ""))
		one_recent = [series()[0], *series()[3:]]  # recent window has a single day
		self.assertFalse(fatigue.detect(one_recent)[0])

	def test_zero_clicks_baseline_cannot_drop(self):
		rows = series(recent={"clicks": 0, "link_clicks": 0}, base={"clicks": 0, "link_clicks": 0})
		self.assertEqual(fatigue.detect(rows), (False, ""))

	def test_zero_clicks_recent_is_full_drop(self):
		rows = series(recent={"clicks": 0, "link_clicks": 0})
		flag, reason = fatigue.detect(rows)
		self.assertTrue(flag)
		self.assertIn("(-100%)", reason)

	def test_ctr_boundary(self):
		# 20 -> 15 clicks per 1000 = exactly -25 %: flagged; 16 = -20 %: not
		self.assertTrue(fatigue.detect(series(recent={"clicks": 15, "link_clicks": 15}))[0])
		self.assertFalse(fatigue.detect(series(recent={"clicks": 16, "link_clicks": 16}))[0])

	def test_frequency_and_spend_thresholds(self):
		drop = {"clicks": 5, "link_clicks": 5}
		self.assertFalse(fatigue.detect(series(recent={**drop, "frequency": 2.4}))[0])
		self.assertTrue(fatigue.detect(series(recent={**drop, "frequency": 2.5}))[0])
		self.assertFalse(fatigue.detect(series(recent={**drop, "spend": 66}))[0])  # 198 < 200
		self.assertTrue(fatigue.detect(series(recent={**drop, "spend": 67}))[0])

	def test_frequency_falls_back_to_impressions_over_reach(self):
		rows = series(recent={"clicks": 5, "link_clicks": 5, "frequency": 0, "reach": 250})  # 1000/250 = 4
		self.assertIn("frequency 4.0", fatigue.detect(rows)[1])

	def test_plain_ctr_when_no_link_clicks(self):
		rows = series(recent={"clicks": 10, "link_clicks": 0}, base={"clicks": 20, "link_clicks": 0})
		flag, reason = fatigue.detect(rows)
		self.assertTrue(flag)
		self.assertTrue(reason.startswith("CTR 2.0% → 1.0%"))

	def test_cost_rise_path_purchases(self):
		same_ctr = {"clicks": 20, "link_clicks": 20}
		rows = series(recent={**same_ctr, "purchases": 2}, base={**same_ctr, "purchases": 4})
		# cost per purchase: baseline 100/4 = 25, recent 100/2 = 50 -> +100 %
		flag, reason = fatigue.detect(rows)
		self.assertTrue(flag)
		self.assertIn("rising cost per purchase 25 → 50 EGP (+100%)", reason)
		self.assertNotIn("CTR", reason)

	def test_cost_rise_uses_messages_without_purchases(self):
		same_ctr = {"clicks": 20, "link_clicks": 20}
		rows = series(
			recent={**same_ctr, "messaging_conversations": 2}, base={**same_ctr, "messaging_conversations": 4}
		)
		self.assertIn("cost per message", fatigue.detect(rows)[1])

	def test_cost_rise_below_40_not_flagged(self):
		same_ctr = {"clicks": 20, "link_clicks": 20}
		# 100/6 = 16.7 vs 100/7 = 14.3 -> +17 %
		rows = series(recent={**same_ctr, "purchases": 6}, base={**same_ctr, "purchases": 7})
		self.assertFalse(fatigue.detect(rows)[0])

	def test_cost_rise_needs_high_frequency(self):
		same_ctr = {"clicks": 20, "link_clicks": 20, "frequency": 1.2}
		rows = series(recent={**same_ctr, "purchases": 1}, base={**same_ctr, "purchases": 4})
		self.assertFalse(fatigue.detect(rows)[0])

	def test_custom_currency_and_windows(self):
		rows = series(recent={"clicks": 5, "link_clicks": 5}, recent_days=2, baseline_days=5)
		flag, reason = fatigue.detect(rows, 2, 5, currency="USD")
		self.assertTrue(flag)
		self.assertIn("last 2 days: 200 USD", reason)


class NewlyFatiguedTests(unittest.TestCase):
	def test_only_when_flag_turns_on(self):
		self.assertTrue(fatigue.newly_fatigued(0, True))
		self.assertTrue(fatigue.newly_fatigued(None, True))
		self.assertFalse(fatigue.newly_fatigued(1, True))
		self.assertFalse(fatigue.newly_fatigued(0, False))

	def test_alert_text_combines(self):
		subject, body = fatigue.alert_text(
			[{"ad_name": "A", "reason": "r1", "url": "u1"}, {"ad_name": "B", "reason": "r2", "url": ""}]
		)
		self.assertEqual(subject, "2 ads showing fatigue")
		self.assertIn("- A: r1", body)
		self.assertIn("u1", body)
		self.assertIn("- B: r2", body)
		self.assertTrue(fatigue.alert_text([{"ad_name": "A", "reason": "r"}])[0].startswith("1 ad "))


class RunTests(unittest.TestCase):
	def setUp(self):
		patches = [
			mock.patch.object(fatigue.frappe, "get_single"),
			mock.patch.object(fatigue.frappe, "get_all"),
			mock.patch.object(fatigue.frappe, "db"),
			mock.patch.object(fatigue.frappe.utils, "nowdate", return_value=END.isoformat()),
			mock.patch("jarz_social.services.alerts.send_alert"),
			# The real now_datetime reads the timezone through frappe.db, which is mocked here.
			mock.patch.object(
				fatigue.frappe.utils, "now_datetime", return_value=datetime(2026, 10, 20, 7, 0)
			),
		]
		mocks = [p.start() for p in patches]
		for p in patches:
			self.addCleanup(p.stop)
		self.get_single, self.get_all, self.db, _, self.send, _ = mocks
		self.get_single.return_value = {}  # plain dict: .get works, every default applies

	def _ads(self, *ads):
		daily = []
		for ad in ads:
			for r in ad["rows"]:
				daily.append({**r, "ad_id": ad["name"]})
		self.get_all.side_effect = [
			[{k: v for k, v in a.items() if k != "rows"} for a in ads],
			daily,
		]

	def test_alerts_once_for_newly_fatigued_and_sets_fields(self):
		bad = series(recent={"clicks": 5, "link_clicks": 5})
		self._ads(
			{"name": "A1", "ad_name": "One", "effective_status": "ACTIVE", "fatigue_flag": 0, "rows": bad},
			{"name": "A2", "ad_name": "Two", "effective_status": "ACTIVE", "fatigue_flag": 1, "rows": bad},
			{
				"name": "A3",
				"ad_name": "Three",
				"effective_status": "ACTIVE",
				"fatigue_flag": 0,
				"rows": series(),
			},
		)
		result = fatigue.run()
		self.assertEqual(result, {"status": "ok", "checked": 3, "flagged": 2, "new": 1})
		self.send.assert_called_once()
		self.assertIn("One", self.send.call_args.args[1])
		self.assertNotIn("Two", self.send.call_args.args[1])
		a1 = next(c for c in self.db.set_value.call_args_list if c.args[1] == "A1")
		self.assertEqual(a1.args[2]["fatigue_flag"], 1)
		self.assertIn("fatigue_detected_at", a1.args[2])
		a2 = next(c for c in self.db.set_value.call_args_list if c.args[1] == "A2")
		self.assertNotIn("fatigue_detected_at", a2.args[2])  # still fatigued: detection time kept

	def test_recovered_ad_is_cleared_without_alert(self):
		self._ads(
			{
				"name": "A1",
				"ad_name": "One",
				"effective_status": "ACTIVE",
				"fatigue_flag": 1,
				"rows": series(),
			}
		)
		fatigue.run()
		self.send.assert_not_called()
		self.assertEqual(self.db.set_value.call_args.args[2]["fatigue_flag"], 0)

	def test_paused_flagged_ad_is_cleared(self):
		self._ads(
			{
				"name": "A1",
				"ad_name": "One",
				"effective_status": "PAUSED",
				"last_spend_date": "2026-09-01",
				"fatigue_flag": 1,
				"rows": [],
			},
		)
		fatigue.run()
		self.assertEqual(self.db.set_value.call_args.args[2]["fatigue_flag"], 0)

	def test_disabled_setting_skips(self):
		self.get_single.return_value = {"fatigue_enabled": 0}
		self.assertEqual(fatigue.run(), {"status": "disabled"})
		self.get_all.assert_not_called()


class DailySyncHookTests(unittest.TestCase):
	def _patched(self, sync_result, fatigue_side_effect=None):
		stack = [
			mock.patch.object(ads_insights, "sync", return_value=sync_result),
			mock.patch.object(ads_insights, "lookback_since", return_value="2026-10-13"),
			mock.patch.object(ads_insights.frappe.db, "get_single_value", return_value=1),
			mock.patch.object(fatigue, "run", side_effect=fatigue_side_effect),
			mock.patch.object(ads_insights.frappe, "log_error"),
		]
		mocks = [p.start() for p in stack]
		for p in stack:
			self.addCleanup(p.stop)
		return mocks

	def test_runs_fatigue_after_ok_sync(self):
		mocks = self._patched({"status": "ok"})
		self.assertEqual(ads_insights.daily_sync(), {"status": "ok"})
		mocks[3].assert_called_once()

	def test_skips_fatigue_when_rate_limited(self):
		mocks = self._patched({"status": "rate_limited"})
		ads_insights.daily_sync()
		mocks[3].assert_not_called()

	def test_fatigue_failure_never_fails_the_sync(self):
		mocks = self._patched({"status": "ok"}, fatigue_side_effect=RuntimeError("boom"))
		self.assertEqual(ads_insights.daily_sync(), {"status": "ok"})
		mocks[4].assert_called_once()

	def test_defers_when_meta_client_says_so(self):
		mocks = self._patched({"status": "ok"})
		with mock.patch("jarz_social.services.meta_client.should_defer", create=True, return_value=True):
			self.assertIsNone(ads_insights.daily_sync())
		mocks[0].assert_not_called()


if __name__ == "__main__":
	unittest.main()
