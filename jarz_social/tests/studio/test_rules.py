import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import rules  # noqa: E402

RULE = {"default_value": 150, "unit": "EGP"}


def _rows(*items):
	return [{"valid_from": f, "value": v, "archived": a} for f, v, a in items]


class TestResolve(unittest.TestCase):
	def test_default_when_no_rows(self):
		self.assertEqual(rules.resolve_value(150, [], date(2026, 11, 25)), 150)

	def test_newest_valid_from_that_has_come(self):
		rows = _rows(("2026-11-01", 160, 0), ("2026-11-17", 150, 0), ("2026-10-01", 185, 0))
		self.assertEqual(rules.resolve_value(999, rows, "2026-11-25"), 150)
		self.assertEqual(rules.resolve_value(999, rows, "2026-11-10"), 160)

	def test_boundary_day_counts(self):
		self.assertEqual(rules.resolve_value(1, _rows(("2026-11-17", 2, 0)), "2026-11-17"), 2)

	def test_future_row_ignored(self):
		self.assertEqual(rules.resolve_value(150, _rows(("2026-12-01", 99, 0)), "2026-11-25"), 150)

	def test_archived_row_ignored(self):
		rows = _rows(("2026-11-01", 160, 0), ("2026-11-17", 150, 1))
		self.assertEqual(rules.resolve_value(999, rows, "2026-11-25"), 160)

	def test_all_archived_falls_back_to_default(self):
		self.assertEqual(rules.resolve_value(7, _rows(("2026-11-01", 160, 1)), "2026-11-25"), 7)


class TestTyped(unittest.TestCase):
	def test_by_unit(self):
		self.assertEqual(rules.typed(150.0, "EGP"), 150.0)
		self.assertIsInstance(rules.typed(150, "EGP"), float)
		self.assertIs(type(rules.typed(5.0, "weekday")), int)
		self.assertIs(type(rules.typed(2.0, "ads")), int)
		self.assertEqual(rules.typed(3, "x"), 3.0)
		self.assertIs(rules.typed(1, "0/1"), True)
		self.assertIs(rules.typed(0, "0/1"), False)
		self.assertIsNone(rules.typed(None, "EGP"))


class TestGetRule(unittest.TestCase):
	def setUp(self):
		rules.clear_cache()
		f = rules.frappe
		self.get_value = MagicMock(return_value=dict(RULE))
		self.get_all = MagicMock(return_value=_rows(("2026-11-17", 150, 0)))
		self.patches = [
			patch.object(f.db, "get_value", self.get_value),
			patch.object(f, "get_all", self.get_all),
		]
		for p in self.patches:
			p.start()

	def tearDown(self):
		for p in self.patches:
			p.stop()
		rules.clear_cache()

	def test_dated_value_and_type(self):
		v = rules.get_rule("winner_max_cpp", "2026-11-25")
		self.assertEqual(v, 150.0)
		self.assertIsInstance(v, float)

	def test_before_first_row_uses_default(self):
		self.get_value.return_value = {"default_value": 185, "unit": "EGP"}
		self.assertEqual(rules.get_rule("winner_max_cpp", "2026-11-01"), 185.0)

	def test_int_unit(self):
		self.get_value.return_value = {"default_value": 5, "unit": "weekday"}
		self.get_all.return_value = []
		self.assertIs(type(rules.get_rule("test_round_weekday", date(2026, 11, 25))), int)

	def test_cached_per_request(self):
		rules.get_rule("k", "2026-11-25")
		rules.get_rule("k", "2026-11-25")
		self.assertEqual(self.get_all.call_count, 1)
		rules.get_rule("k", "2026-11-26")  # other date: not the same cache entry
		self.assertEqual(self.get_all.call_count, 2)

	def test_unknown_rule_refused(self):
		self.get_value.return_value = None
		with self.assertRaises(rules.frappe.ValidationError):
			rules.get_rule("nope", "2026-11-25")


class TestCheckRows(unittest.TestCase):
	def row(self, name, vf, value=1, note="", archived=0):
		return {"name": name, "valid_from": vf, "value": value, "note": note, "archived": archived}

	def test_duplicate_active_date_refused(self):
		errs = rules.check_rule_rows([self.row(None, "2026-11-01"), self.row(None, "2026-11-01")], [], True)
		self.assertTrue(any("share the date" in e for e in errs))

	def test_duplicate_with_archived_row_allowed(self):
		rows = [self.row("a", "2026-11-01", archived=1), self.row("b", "2026-11-01")]
		self.assertEqual(rules.check_rule_rows(rows, rows, True), [])

	def test_non_numeric_refused(self):
		errs = rules.check_rule_rows([self.row(None, "2026-11-01", value="abc")], [], True)
		self.assertTrue(any("number" in e for e in errs))

	def test_row_deleted_refused_even_for_founder(self):
		old = [self.row("a", "2026-11-01")]
		self.assertTrue(rules.check_rule_rows([], old, True))

	def test_older_row_needs_founder(self):
		old = [self.row("a", "2026-11-17")]
		new = old + [self.row(None, "2026-11-01")]
		self.assertTrue(rules.check_rule_rows(new, old, False))
		self.assertEqual(rules.check_rule_rows(new, old, True), [])

	def test_newer_row_ok_for_service(self):
		old = [self.row("a", "2026-11-17")]
		new = old + [self.row(None, "2026-11-25")]
		self.assertEqual(rules.check_rule_rows(new, old, False), [])

	def test_service_cannot_edit_or_archive_existing(self):
		old = [self.row("a", "2026-11-17", value=150)]
		self.assertTrue(rules.check_rule_rows([self.row("a", "2026-11-17", value=140)], old, False))
		self.assertTrue(rules.check_rule_rows([self.row("a", "2026-11-17", value=150, archived=1)], old, False))
		self.assertEqual(rules.check_rule_rows([self.row("a", "2026-11-17", value=140)], old, True), [])

	def test_unchanged_existing_rows_pass_for_service(self):
		old = [self.row("a", "2026-11-17", value=150.0)]
		self.assertEqual(rules.check_rule_rows([self.row("a", "2026-11-17", value=150)], old, False), [])


class TestSetRule(unittest.TestCase):
	def setUp(self):
		rules.clear_cache()

	def test_needs_role(self):
		with patch.object(rules.actor, "assert_role", side_effect=rules.frappe.PermissionError("no")):
			with self.assertRaises(rules.frappe.PermissionError):
				rules.set_rule("k", 1, "2026-11-25", "why")

	def test_appends_dated_row_and_saves(self):
		doc = MagicMock()
		with patch.object(rules.actor, "assert_role") as ar, patch.object(
			rules.frappe, "get_doc", return_value=doc
		), patch.object(rules, "get_rule", return_value=140.0):
			out = rules.set_rule("k", "140", "2026-11-25", "why")
		ar.assert_called_once_with("Studio Founder", "Studio Service")
		doc.append.assert_called_once()
		args = doc.append.call_args[0]
		self.assertEqual(args[0], "dated_values")
		self.assertEqual(args[1]["value"], 140.0)
		self.assertEqual(args[1]["valid_from"], date(2026, 11, 25))
		doc.save.assert_called_once_with(ignore_permissions=True)
		self.assertEqual(out, 140.0)

	def test_non_numeric_refused(self):
		with patch.object(rules.actor, "assert_role"):
			with self.assertRaises(rules.frappe.ValidationError):
				rules.set_rule("k", "abc", "2026-11-25", "")


class TestSeed(unittest.TestCase):
	def test_seed_file_complete(self):
		seed = rules.load_seed()
		keys = [r["rule_key"] for r in seed]
		self.assertEqual(len(keys), len(set(keys)))
		self.assertGreaterEqual(len(keys), 50)
		for r in seed:
			self.assertTrue(r["meaning"])
			self.assertIsInstance(r["default_value"], (int, float))
		for dropped in ("approval_mode", "veto_hours", "veto_keep_pct", "veto_morning_hour"):
			self.assertNotIn(dropped, keys)
		self.assertIn("trial_grace_h", keys)

	def test_seed_is_idempotent(self):
		created = []
		fake_doc = MagicMock()
		fake_doc.insert.side_effect = lambda **k: None
		present = {"winner_max_cpp"}
		with patch.object(rules.frappe.db, "exists", side_effect=lambda dt, k: k in present), patch.object(
			rules.frappe, "get_doc", side_effect=lambda d: created.append(d["rule_key"]) or fake_doc
		):
			first = rules.seed_rules()
		self.assertNotIn("winner_max_cpp", created)
		self.assertIn("winner_max_cpp", first["existing"])
		self.assertEqual(len(first["created"]) + 1, len(rules.load_seed()))
		with patch.object(rules.frappe.db, "exists", return_value=True), patch.object(rules.frappe, "get_doc") as gd:
			second = rules.seed_rules()
		gd.assert_not_called()
		self.assertEqual(second["created"], [])
		json.dumps(second)


if __name__ == "__main__":
	unittest.main()
