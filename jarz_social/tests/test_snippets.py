import unittest
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.api import snippets


class TestSnippets(unittest.TestCase):
	def test_active_only_and_filters(self):
		with patch.object(snippets.frappe, "only_for"), patch.object(snippets.frappe, "get_all", return_value=[]) as ga:
			snippets.list_snippets(kind="Sign-off", language="Arabic")
		kw = ga.call_args[1]
		self.assertEqual(kw["filters"]["active"], 1)
		self.assertEqual(kw["filters"]["kind"], "Sign-off")
		self.assertEqual(kw["filters"]["language"], ["in", ["Arabic", "Both"]])

	def test_no_filters(self):
		with patch.object(snippets.frappe, "only_for"), patch.object(snippets.frappe, "get_all", return_value=[]) as ga:
			snippets.list_snippets()
		self.assertEqual(ga.call_args[1]["filters"], {"active": 1})

	def test_bump_increments(self):
		with patch.object(snippets.frappe, "only_for"), \
			patch.object(snippets.frappe.db, "exists", return_value=True), \
			patch.object(snippets.frappe.db, "sql") as sql, \
			patch.object(snippets.frappe.db, "get_value", return_value=4):
			self.assertEqual(snippets.bump("S1"), 4)
		self.assertIn("use_count", sql.call_args[0][0])
		self.assertEqual(sql.call_args[0][1], ("S1",))

	def test_bump_unknown(self):
		with patch.object(snippets.frappe, "only_for"), patch.object(snippets.frappe.db, "exists", return_value=False):
			with self.assertRaises(Exception):
				snippets.bump("nope")


if __name__ == "__main__":
	unittest.main()
