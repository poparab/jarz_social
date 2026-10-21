"""Weekly digest: send-day / once-per-week logic and message building. No site needed."""

from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import digest

MON = date(2026, 10, 19)  # ISO week 43
TUE = date(2026, 10, 20)


class ShouldSendTests(unittest.TestCase):
	def test_only_on_configured_day(self):
		self.assertTrue(digest.should_send(MON, "Monday", None))
		self.assertFalse(digest.should_send(TUE, "Monday", None))
		self.assertTrue(digest.should_send(TUE, "tuesday", ""))

	def test_default_and_bad_day_mean_monday(self):
		self.assertTrue(digest.should_send(MON, None, None))
		self.assertTrue(digest.should_send(MON, "Someday", None))

	def test_once_per_iso_week(self):
		self.assertFalse(digest.should_send(MON, "Monday", "2026-W43"))
		self.assertTrue(digest.should_send(MON, "Monday", "2026-W42"))
		self.assertEqual(digest.iso_week_key(date(2026, 12, 31)), "2026-W53")


class PureTests(unittest.TestCase):
	def test_windows_are_seven_days_each_and_adjacent(self):
		this, prev = digest.windows(MON)
		self.assertEqual(this, (date(2026, 10, 12), date(2026, 10, 18)))
		self.assertEqual(prev, (date(2026, 10, 5), date(2026, 10, 11)))

	def test_delta(self):
		self.assertEqual(digest.delta(110, 100), " (+10%)")
		self.assertEqual(digest.delta(95, 100), " (-5%)")
		self.assertEqual(digest.delta(5, 0), " (new)")
		self.assertEqual(digest.delta(0, 0), "")

	def test_split_best_worst_never_overlaps(self):
		rows = [{"post": f"P{i}"} for i in range(7)]
		top, bottom = digest.split_best_worst(rows)
		self.assertEqual([r["post"] for r in top], ["P0", "P1", "P2", "P3", "P4"])
		self.assertEqual([r["post"] for r in bottom], ["P6", "P5"])
		top, bottom = digest.split_best_worst(rows[:3])
		self.assertEqual((len(top), bottom), (3, []))

	def _data(self, **kw):
		cur = {"posts": 5, "reach": 12000, "spend": 900, "orders": 12, "revenue": 5400, "cost_per_order": 75}
		prev = {"posts": 4, "reach": 10000, "spend": 800, "orders": 0, "revenue": 0, "cost_per_order": 0}
		d = {
			"label": "2026-W42",
			"currency": "EGP",
			"cur": cur,
			"prev": prev,
			"top": [],
			"bottom": [],
			"best_time": "",
			"graduate": [],
			"fatigued": [],
			"failed": [],
		}
		d.update(kw)
		return d

	def test_message_numbers_and_sections(self):
		subject, body = digest.build_message(
			self._data(
				top=[{"post": "SP-1", "title": "Mango", "score": 81.2, "url": "https://x/1"}],
				failed=[{"name": "SP-2", "title": None, "error": "token expired", "url": "https://x/2"}],
				best_time="Friday 20:00",
			)
		)
		self.assertEqual(subject, "Weekly digest 2026-W42")
		self.assertIn("Posts published: 5 (+25%)", body)
		self.assertIn("Orders from social (ERP): 12 (new)", body)
		self.assertIn("Cost per order: 75 EGP", body)
		self.assertIn("- Mango (score 81): https://x/1", body)
		self.assertIn("token expired", body)
		self.assertIn("Friday 20:00", body)
		self.assertNotIn("Nothing needs attention", body)

	def test_quiet_week(self):
		_, body = digest.build_message(self._data())
		self.assertIn("Nothing needs attention.", body)


class WeeklyTests(unittest.TestCase):
	def setUp(self):
		self.cache = mock.MagicMock()
		patches = [
			mock.patch.object(digest.frappe, "get_single"),
			mock.patch.object(digest.frappe, "cache", return_value=self.cache),
			mock.patch.object(digest.frappe.utils, "nowdate", return_value=MON.isoformat()),
			mock.patch.object(digest, "gather", return_value={"x": 1}),
			mock.patch.object(digest, "build_message", return_value=("subj", "body")),
			mock.patch("jarz_social.services.alerts.send_alert"),
		]
		mocks = [p.start() for p in patches]
		for p in patches:
			self.addCleanup(p.stop)
		self.settings, self.send = mocks[0], mocks[5]
		self.settings.return_value = {"weekly_digest_enabled": 1, "weekly_digest_day": "Monday"}
		self.cache.get_value.return_value = None

	def test_sends_and_records_week(self):
		self.assertEqual(digest.weekly(), {"status": "sent", "week": "2026-W43"})
		self.send.assert_called_once_with("subj", "body")
		self.cache.set_value.assert_called_once_with(digest.CACHE_KEY, "2026-W43")

	def test_second_run_same_week_does_nothing(self):
		self.cache.get_value.return_value = "2026-W43"
		self.assertIsNone(digest.weekly())
		self.send.assert_not_called()

	def test_wrong_day_and_disabled(self):
		self.settings.return_value = {"weekly_digest_enabled": 1, "weekly_digest_day": "Friday"}
		self.assertIsNone(digest.weekly())
		self.settings.return_value = {"weekly_digest_enabled": 0, "weekly_digest_day": "Monday"}
		self.assertIsNone(digest.weekly())
		self.send.assert_not_called()

	def test_missing_settings_default_to_enabled_monday(self):
		self.settings.return_value = {}
		self.assertEqual(digest.weekly()["status"], "sent")

	def test_gather_failure_is_logged_not_raised_and_week_not_marked(self):
		with (
			mock.patch.object(digest, "gather", side_effect=RuntimeError("x")),
			mock.patch.object(digest.frappe, "log_error") as log_error,
		):
			self.assertEqual(digest.weekly(), {"status": "error"})
		log_error.assert_called_once()
		self.cache.set_value.assert_not_called()
		self.send.assert_not_called()


if __name__ == "__main__":
	unittest.main()
