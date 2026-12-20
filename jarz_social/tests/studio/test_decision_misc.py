import unittest
from datetime import date, datetime
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import notify, reports, scorecard, signals

FOUNDER = ["Studio Founder"]
LEAD = ["Studio Marketing Lead"]
CREATOR = ["Studio Creator"]
SERVICE = ["Studio Service"]


class TestReports(unittest.TestCase):
	def test_url_must_be_https(self):
		self.assertIsNone(reports.check_url(""))
		self.assertIsNone(reports.check_url("https://claude.ai/code/artifact/x"))
		self.assertTrue(reports.check_url("http://claude.ai/x"))
		self.assertTrue(reports.check_url("https://"))
		self.assertTrue(reports.check_url("javascript:alert(1)"))

	def test_json(self):
		self.assertIsNone(reports.check_json(None))
		self.assertIsNone(reports.check_json('{"a": 1}'))
		self.assertTrue(reports.check_json("{oops"))

	def test_evaluate(self):
		ok = {"report_date": "2026-11-25", "report_kind": "Plan", "url": "https://x.y/z"}
		self.assertEqual(reports.evaluate(ok), [])
		self.assertTrue(reports.evaluate({**ok, "report_date": None}))
		self.assertTrue(reports.evaluate({**ok, "report_kind": "Memo"}))


class TestScorecard(unittest.TestCase):
	def test_sunday_only(self):
		self.assertIsNone(scorecard.check_week("2026-11-22"))  # a Sunday
		self.assertTrue(scorecard.check_week("2026-11-23"))  # Monday
		self.assertTrue(scorecard.check_week(None))
		self.assertTrue(scorecard.is_sunday(date(2026, 11, 29)))
		self.assertTrue(scorecard.is_sunday(datetime(2026, 11, 29, 8)))

	def test_week_end_and_name(self):
		self.assertEqual(scorecard.week_end_for("2026-11-22"), date(2026, 11, 28))
		self.assertEqual(scorecard.name_for("2026-11-22"), "SC-2026-11-22")

	def test_person_cannot_edit_system_fields(self):
		for roles in (FOUNDER, LEAD, CREATOR):
			self.assertEqual(scorecard.disallowed_changes({"orders"}, roles), ["orders"])

	def test_service_may_write_system_fields(self):
		self.assertEqual(scorecard.disallowed_changes({"orders", "gate_pixel"}, SERVICE), [])
		self.assertEqual(scorecard.disallowed_changes({"orders"}, ["System Manager"]), [])

	def test_creator_lines_only(self):
		self.assertEqual(scorecard.disallowed_changes({"lines"}, CREATOR), [])
		self.assertEqual(scorecard.disallowed_changes({"lines", "review_notes"}, CREATOR), ["review_notes"])

	def test_lead_and_founder_edit_person_fields(self):
		changed = {"whatsapp_first_reply_min", "review_notes", "actions_agreed", "lines"}
		self.assertEqual(scorecard.disallowed_changes(changed, LEAD), [])
		self.assertEqual(scorecard.disallowed_changes(changed, FOUNDER), [])

	def test_story_lead_edits_nothing(self):
		self.assertEqual(scorecard.disallowed_changes({"lines"}, ["Studio Story Lead"]), ["lines"])

	def test_system_and_person_fields_do_not_overlap(self):
		self.assertFalse(set(scorecard.SYSTEM_FIELDS) & set(scorecard.PERSON_FIELDS))

	def test_reviewed_needs_reviewer(self):
		self.assertTrue(scorecard.check_review({"status": "Reviewed"}))
		self.assertEqual(scorecard.check_review({"status": "Reviewed", "reviewed_by": "ali"}), [])
		self.assertEqual(scorecard.check_review({"status": "Filling"}), [])

	def test_reviewed_actor(self):
		self.assertIsNone(scorecard.check_review_actor("Ready", "Reviewed", LEAD))
		self.assertIsNone(scorecard.check_review_actor("Ready", "Reviewed", FOUNDER))
		self.assertTrue(scorecard.check_review_actor("Ready", "Reviewed", CREATOR))
		self.assertIsNone(scorecard.check_review_actor("Reviewed", "Reviewed", CREATOR))

	def test_system_lines_protected(self):
		sys_line = {"label": "x", "value": "1", "source": "system"}
		mine = {"label": "y", "value": "2", "source": "person"}
		self.assertEqual(scorecard.line_violations([sys_line], [sys_line, mine], CREATOR), [])
		self.assertTrue(scorecard.line_violations([sys_line], [mine], CREATOR))
		self.assertTrue(scorecard.line_violations([], [sys_line], LEAD))
		self.assertEqual(scorecard.line_violations([], [sys_line], SERVICE), [])

	def test_gates(self):
		gates = dict.fromkeys(
			("gate_pixel", "gate_holdout", "gate_new_customer_cost", "gate_frequency", "gate_whatsapp"), 1
		)
		self.assertTrue(scorecard.gates_all_held(gates))
		self.assertFalse(scorecard.gates_all_held({**gates, "gate_holdout": 0}))


class TestSignals(unittest.TestCase):
	def test_name(self):
		self.assertEqual(
			signals.signal_name(date(2026, 11, 25), "paid", "jobs-checks", "cpp-high"),
			"2026-11-25:paid:jobs-checks:cpp-high",
		)

	def test_rerun_builds_same_name(self):
		a = signals.signal_name("2026-11-25", "paid", "jobs-checks", "k  1")
		b = signals.signal_name(date(2026, 11, 25), "paid", " jobs-checks ", "k 1")
		self.assertEqual(a, b)

	def test_other_day_other_name(self):
		self.assertNotEqual(
			signals.signal_name("2026-11-25", "paid", "s", "k"), signals.signal_name("2026-11-26", "paid", "s", "k")
		)

	def test_evaluate(self):
		ok = {"signal_date": "2026-11-25", "section": "ai", "src": "s", "signal_key": "k", "level": "warn", "text": "t"}
		self.assertEqual(signals.evaluate(ok), [])
		self.assertTrue(signals.evaluate({**ok, "section": "today"}))
		self.assertTrue(signals.evaluate({**ok, "level": "fatal"}))
		self.assertTrue(signals.evaluate({**ok, "signal_key": " "}))

	def test_stop_sign_levels(self):
		for lvl in ("stop", "red", "bad", "warn"):
			self.assertTrue(signals.is_stop_sign(lvl))
		for lvl in ("action", "info", "ok"):
			self.assertFalse(signals.is_stop_sign(lvl))

	def test_upsert_updates_existing(self):
		import frappe

		values = {"signal_date": "2026-11-25", "section": "paid", "src": "s", "signal_key": "k", "text": "new"}
		with patch.object(frappe.db, "exists", return_value=True), patch.object(frappe, "get_doc") as gd:
			self.assertEqual(signals.upsert(values), ("2026-11-25:paid:s:k", False))
			gd.return_value.save.assert_called_once()
			gd.return_value.insert.assert_not_called()
			gd.return_value.update.assert_called_once_with({"text": "new"})

	def test_upsert_inserts_new(self):
		import frappe

		values = {"signal_date": "2026-11-25", "section": "paid", "src": "s", "signal_key": "k", "text": "t"}
		with patch.object(frappe.db, "exists", return_value=False), patch.object(frappe, "get_doc") as gd:
			gd.return_value.name = "2026-11-25:paid:s:k"
			self.assertEqual(signals.upsert(values), ("2026-11-25:paid:s:k", True))
			gd.return_value.insert.assert_called_once()


class TestNotifyDedupe(unittest.TestCase):
	def test_stable_and_distinct(self):
		a = notify.dedupe_key("a@x", "Studio Decision", "DEC-00001", notify.DECISION_WAITING, date(2026, 11, 25))
		b = notify.dedupe_key("a@x", "Studio Decision", "DEC-00001", "decision_waiting", "2026-11-25")
		self.assertEqual(a, b)
		self.assertNotEqual(a, notify.dedupe_key("b@x", "Studio Decision", "DEC-00001", "decision_waiting", "2026-11-25"))
		self.assertNotEqual(a, notify.dedupe_key("a@x", "Studio Decision", "DEC-00001", "decision_waiting", "2026-11-26"))

	def test_datetime_uses_its_day(self):
		self.assertTrue(
			notify.dedupe_key("a", "D", "n", notify.PAID_DUE, datetime(2026, 11, 25, 23, 59)).endswith("2026-11-25")
		)

	def test_unknown_event_refused(self):
		with self.assertRaises(ValueError):
			notify.dedupe_key("a", "D", "n", "bogus", "2026-11-25")

	def test_fourteen_events(self):
		self.assertEqual(len(notify.EVENTS), 14)  # post_blocked (post watch, 21 Dec 2026)
		self.assertEqual(len(set(notify.EVENTS)), 14)


if __name__ == "__main__":
	unittest.main()
