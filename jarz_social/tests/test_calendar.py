"""Site-less tests for the pure week layout in jarz_social.api.calendar."""

import datetime as dt
import importlib.util
import os
import sys
import types
import unittest


def _load():
	from jarz_social.tests import _frappe_stub

	_frappe_stub.install()
	path = os.path.join(os.path.dirname(__file__), "..", "api", "calendar.py")
	spec = importlib.util.spec_from_file_location("jarz_social_api_calendar_under_test", path)
	mod = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(mod)
	return mod


cal = _load()

SLOTS = [
	{"weekday": "Saturday", "slot_time": dt.timedelta(hours=19), "slot_kind": "Reel", "label": "Evening reel"},
	{"weekday": "Sunday", "slot_time": "12:30:00", "slot_kind": "Static or Carousel", "label": "Noon"},
	{"weekday": "Sunday", "slot_time": dt.timedelta(hours=19), "slot_kind": "Reel", "label": "Evening reel"},
	{"weekday": "Monday", "slot_time": "", "slot_kind": "Story", "label": "bad"},
]


class TestBuildWeek(unittest.TestCase):
	def test_week_start_saturday_first(self):
		# 2026-10-21 is a Wednesday; Saturday-first week starts 2026-10-17
		self.assertEqual(cal.week_start_for("2026-10-21"), dt.date(2026, 10, 17))
		self.assertEqual(cal.week_start_for("2026-10-17"), dt.date(2026, 10, 17))
		self.assertEqual(cal.week_start_for("2026-10-16"), dt.date(2026, 10, 10))
		self.assertEqual(cal.week_start_for("2026-10-21", "Monday"), dt.date(2026, 10, 19))
		self.assertEqual(cal.week_start_for("2026-10-21", "nonsense"), dt.date(2026, 10, 17))

	def test_days_and_slots(self):
		w = cal.build_week(SLOTS, [], "2026-10-17")
		self.assertEqual(len(w["days"]), 7)
		self.assertEqual(w["days"][0], {"date": "2026-10-17", "weekday": "Saturday"})
		self.assertEqual(w["days"][6]["weekday"], "Friday")
		self.assertEqual(w["times"], ["12:30", "19:00"])
		keys = [s["key"] for s in w["slots"]]
		self.assertEqual(keys, ["2026-10-18 12:30", "2026-10-17 19:00", "2026-10-18 19:00"])
		self.assertEqual(w["slots"][0]["kind"], "Static or Carousel")

	def test_post_lands_in_slot(self):
		posts = [{"name": "SP-1", "slot_time": dt.datetime(2026, 10, 17, 19, 0), "status": "Draft"}]
		w = cal.build_week(SLOTS, posts, "2026-10-17")
		self.assertEqual(list(w["cells"]), ["2026-10-17 19:00"])
		p = w["cells"]["2026-10-17 19:00"][0]
		self.assertTrue(p["in_slot"])
		self.assertEqual(p["time"], "19:00")
		self.assertEqual(w["other"], {})

	def test_off_slot_post_goes_to_other_sorted(self):
		posts = [
			{"name": "B", "slot_time": "2026-10-19 15:00:00"},
			{"name": "A", "slot_time": "2026-10-19 09:15:30"},
		]
		w = cal.build_week(SLOTS, posts, "2026-10-17")
		self.assertEqual([p["name"] for p in w["other"]["2026-10-19"]], ["A", "B"])
		self.assertFalse(w["other"]["2026-10-19"][0]["in_slot"])
		self.assertEqual(w["cells"], {})

	def test_same_time_wrong_weekday_is_other(self):
		# Monday 19:00 is not a slot (only Sat/Sun have 19:00)
		w = cal.build_week(SLOTS, [{"name": "X", "slot_time": "2026-10-19 19:00:00"}], "2026-10-17")
		self.assertEqual(list(w["other"]), ["2026-10-19"])

	def test_posts_outside_week_ignored(self):
		posts = [
			{"name": "old", "slot_time": "2026-10-16 19:00:00"},
			{"name": "next", "slot_time": "2026-10-24 19:00:00"},
			{"name": "none", "slot_time": None},
		]
		w = cal.build_week(SLOTS, posts, "2026-10-17")
		self.assertEqual(w["cells"], {})
		self.assertEqual(w["other"], {})

	def test_two_posts_one_slot_and_input_not_mutated(self):
		a = {"name": "A", "slot_time": "2026-10-18 12:30:00"}
		b = {"name": "B", "slot_time": "2026-10-18 12:30:00"}
		w = cal.build_week(SLOTS, [b, a], "2026-10-18")
		self.assertEqual([p["name"] for p in w["cells"]["2026-10-18 12:30"]], ["A", "B"])
		self.assertNotIn("date", a)

	def test_hhmm(self):
		self.assertEqual(cal._hhmm(dt.timedelta(hours=9, minutes=5)), "09:05")
		self.assertEqual(cal._hhmm("7:00:00"), "07:00")
		self.assertEqual(cal._hhmm(dt.time(21, 30)), "21:30")
		self.assertEqual(cal._hhmm(None), "")

	def test_is_sent_back(self):
		self.assertTrue(cal.is_sent_back("Scheduled", "Draft"))
		self.assertTrue(cal.is_sent_back("Scheduled", "Draft"))
		self.assertFalse(cal.is_sent_back("Draft", "Draft"))
		self.assertFalse(cal.is_sent_back("Scheduled", "Scheduled"))


if __name__ == "__main__":
	unittest.main()
