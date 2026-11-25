"""``services/studio/text.py``: plain text that Frappe's save keeps whole."""

import unittest

from jarz_social.services.studio import text
from jarz_social.tests.studio._stub import frappe_sanitize

LO, HI = "‹", "›"


class TestPlain(unittest.TestCase):
	def test_a_tag_looking_fragment_keeps_its_words(self):
		self.assertEqual(text.plain("Fix <Two words> now"), f"Fix {LO}Two words{HI} now")
		self.assertEqual(text.plain("a <b>bold</b> move"), f"a {LO}b{HI}bold{LO}/b{HI} move")

	def test_text_frappe_leaves_alone_is_left_alone(self):
		for s in ("<3 jars", "a > b", "3 < 4", "plain", "", "<", "<!-- note -->", "x <3 and y> z", '{"a": "<b>"}', "[1, 2]"):
			self.assertEqual(text.plain(s), s, s)

	def test_json_is_not_touched(self):
		self.assertFalse(text.has_tag('{"t": "<Two words>"}'))

	def test_not_text_passes_through(self):
		for v in (None, 3, 2.5, True, ["<a>"], {"k": "<a>"}):
			self.assertIs(text.plain(v), v)

	def test_after_plain_frappe_changes_nothing(self):
		for s in ("Fix <Two words> now", "<b>x</b> & y", "a<br>b", "<Word>", "lots <A> of <B c> and </D>", "<p>one</p>\n<p>two</p>"):
			self.assertTrue(text.has_tag(s), s)
			self.assertEqual(frappe_sanitize(text.plain(s)), text.plain(s), s)
			self.assertNotEqual(frappe_sanitize(s), s, s)  # without the helper the words are lost

	def test_it_triggers_where_an_html_parser_finds_a_tag(self):
		try:
			from bs4 import BeautifulSoup
		except ImportError:  # pragma: no cover
			self.skipTest("bs4 not installed")
		for s in ("Fix <Two words> now", "<3 jars", "a > b", "x<y and z>w", "</b>", "<a href='x'>l</a>", "<!-- c -->", "1 <2 and 3> 0", "<>", "< b>", "plain"):
			found = bool(BeautifulSoup(s, "html.parser").find())
			self.assertEqual(text.has_tag(s), found, s)

	def test_exempt_fields_are_the_ones_frappe_skips(self):
		for t in ("Code", "Attach", "Attach Image", "Barcode"):
			self.assertTrue(text.exempt({"fieldtype": t}))
		self.assertTrue(text.exempt({"fieldtype": "Data", "ignore_xss_filter": 1}))
		self.assertTrue(text.exempt({"fieldtype": "Data", "options": "Email"}))
		for t in ("Data", "Small Text", "Text", "Text Editor", "Select"):
			self.assertFalse(text.exempt({"fieldtype": t}))

	def test_deep(self):
		self.assertEqual(text.plain_deep({"a": ["<X y>", 1], "b": {"c": "<Z>"}}), {"a": [f"{LO}X y{HI}", 1], "b": {"c": f"{LO}Z{HI}"}})
