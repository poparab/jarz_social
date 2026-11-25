"""A verdict's fixes are plain lines: never a Python dict's text (API_CONTRACT 2.3)."""

from __future__ import annotations

import unittest

from jarz_social.services.studio.fixlines import fix_line
from jarz_social.services.studio.wire import verdict as verdict_wire
from jarz_social.tests.studio.contract import assert_matches_shape

REPR = "{'at': '0.3-5.6 s', 'problem': 'The hook is slow.', 'fix': 'Open on the spoon.'}"


class TestFixLine(unittest.TestCase):
	def test_plain_text_stays(self):
		self.assertEqual(fix_line("12-15 s: cut the closing line"), "12-15 s: cut the closing line")
		self.assertEqual(fix_line("  Move the label  "), "Move the label")
		self.assertEqual((fix_line(None), fix_line("")), ("", ""))

	def test_a_python_repr_string_becomes_a_sentence(self):
		self.assertEqual(fix_line(REPR), "0.3-5.6 s: The hook is slow. Open on the spoon.")
		self.assertEqual(fix_line("{'at': '1 s', 'problem': 'Too dark'}"), "1 s: Too dark")

	def test_a_dict_becomes_a_sentence(self):
		self.assertEqual(fix_line({"at": "2 s", "problem": "Late cut"}), "2 s: Late cut")
		self.assertEqual(fix_line({"problem": "Late cut"}), "Late cut")

	def test_text_that_only_looks_like_a_dict_is_kept_and_nothing_is_evaluated(self):
		for text in ("{not a dict}", "{__import__('os').getcwd(): 1}", "{'a': 1", "{1, 2}"):
			self.assertEqual(fix_line(text), text)

	def test_wire_verdict_returns_strings_for_a_repr_row(self):
		row = {"name": "VD-1", "piece": "PC-00097", "phase": "final", "verdict": "FIX", "judged_on": "2026-11-20"}
		out = verdict_wire.verdict(row, [REPR, "plain line", "", {"at": "3 s", "problem": "x"}])
		self.assertEqual(out["fixes"], ["0.3-5.6 s: The hook is slow. Open on the spoon.", "plain line", "3 s: x"])
		assert_matches_shape(out, "Verdict")


if __name__ == "__main__":
	unittest.main()
