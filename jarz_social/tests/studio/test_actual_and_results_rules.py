"""Site-less tests: Studio Actual, Post Results 72h and Social Banned Word rules (DATA_MODEL 5.3, 5.5, 5.7)."""

from __future__ import annotations

import unittest
from datetime import date

from jarz_social.services.studio import actual_rules as a
from jarz_social.services.studio import results_rules as rr


class ActualTests(unittest.TestCase):
	def test_name(self):
		self.assertEqual(a.actual_name("instagram", "17900"), "instagram:17900")
		self.assertEqual(a.actual_name(" tiktok ", 76), "tiktok:76")

	def test_match_needs_post(self):
		self.assertTrue(a.match_errors("auto", None))
		self.assertTrue(a.match_errors("hand", ""))
		self.assertEqual(a.match_errors("hand", "SP-1"), [])
		self.assertEqual(a.match_errors("", None), [])

	def test_ignored_forbids_post(self):
		self.assertTrue(a.match_errors("ignored", "SP-1"))
		self.assertEqual(a.match_errors("ignored", None), [])

	def test_platform_family(self):
		self.assertTrue(a.platform_fits_channel("instagram", "Story"))
		self.assertTrue(a.platform_fits_channel("instagram", "Trial reel"))
		self.assertFalse(a.platform_fits_channel("instagram", "TikTok"))
		self.assertTrue(a.platform_fits_channel("tiktok", "TikTok"))
		self.assertFalse(a.platform_fits_channel("tiktok", "Feed reel"))
		self.assertTrue(a.platform_fits_channel("facebook", "Feed static"))
		self.assertFalse(a.platform_fits_channel("facebook", "Story"))

	def test_link_effect(self):
		for st in ("Draft", "Checked", "Scheduled", "Failed"):
			self.assertEqual(a.link_effect(st, "Feed reel", "instagram"), "publish", st)
		for st in ("Published", "Cancelled", "Publishing"):
			self.assertEqual(a.link_effect(st, "Feed reel", "instagram"), "none", st)
		self.assertEqual(a.link_effect("Draft", "Feed reel", "tiktok"), "warn")
		self.assertEqual(a.link_effect("Draft", "TikTok", "tiktok"), "publish")
		self.assertEqual(a.link_effect("Draft", "TikTok", "instagram"), "none")


class Results72hTests(unittest.TestCase):
	def _errs(self, **over):
		kw = dict(
			age_bucket="72h",
			post_status="Published",
			hold3_pct=41,
			slot_date=date(2026, 11, 20),
			today=date(2026, 11, 23),
			other_72h_rows=0,
		)
		kw.update(over)
		return rr.results_72h_errors(**kw)

	def test_valid(self):
		self.assertEqual(self._errs(), [])

	def test_other_buckets_never_checked(self):
		for b in ("24h", "3d", "7d", "manual", None):
			self.assertEqual(self._errs(age_bucket=b, post_status="Draft", hold3_pct=None, other_72h_rows=3), [], b)

	def test_post_must_be_published(self):
		self.assertTrue(self._errs(post_status="Scheduled"))

	def test_hold3_required_and_bounded(self):
		self.assertTrue(self._errs(hold3_pct=None))
		self.assertTrue(self._errs(hold3_pct=""))
		self.assertTrue(self._errs(hold3_pct=101))
		self.assertTrue(self._errs(hold3_pct=-1))
		self.assertEqual(self._errs(hold3_pct=0), [])
		self.assertEqual(self._errs(hold3_pct=100), [])

	def test_opens_after_offset(self):
		self.assertEqual(rr.read_opens_on(date(2026, 11, 20)), date(2026, 11, 23))
		self.assertTrue(self._errs(today=date(2026, 11, 22)))
		self.assertEqual(self._errs(today=date(2026, 11, 23)), [])
		self.assertTrue(self._errs(today=date(2026, 11, 24), offset_days=5))

	def test_one_row_per_post(self):
		self.assertTrue(self._errs(other_72h_rows=1))


class BannedWordTests(unittest.TestCase):
	def test_plain_word_row(self):
		self.assertEqual(rr.banned_word_errors("Banned", "cheap"), [])
		self.assertEqual(rr.banned_word_errors("Banned", "جرة"), [])
		self.assertEqual(rr.banned_word_errors("Banned", "(", None, None), [])  # a plain word is never compiled

	def test_offer_pattern_must_compile(self):
		self.assertEqual(rr.banned_word_errors("Offer pattern", r"buy\s+\d+\s+get\s+\d+"), [])
		self.assertTrue(rr.banned_word_errors("Offer pattern", "buy (get"))

	def test_exempt_and_needs_patterns_must_compile(self):
		self.assertEqual(rr.banned_word_errors("Banned", "light", r"light\s+(?:blue|pink)", r"\btop\b"), [])
		self.assertTrue(rr.banned_word_errors("Banned", "light", "[unclosed"))
		self.assertTrue(rr.banned_word_errors("Banned", "top", None, "(?P<x"))

	def test_kinds(self):
		self.assertIn("Offer pattern", rr.BANNED_KINDS)


if __name__ == "__main__":
	unittest.main()
