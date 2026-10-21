"""Site-less tests for services/attribution.py (links, promo tokens, windows, rules, roll-up)."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from urllib.parse import parse_qs, urlparse

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import attribution as at


def inv(name, day, content="", promo="", uid="", net=100):
	return {
		"name": name,
		"posting_date": day,
		"base_net_total": net,
		"woo_utm_content": content,
		"custom_promo_codes": promo,
		"woo_utm_id": uid,
	}


class TrackingUrl(unittest.TestCase):
	def test_tags_added(self):
		url = at.build_tracking_url("https://orderjarz.com", "instagram", "social", "oct", "SP-2026-00001")
		q = parse_qs(urlparse(url).query)
		self.assertEqual(q["utm_source"], ["instagram"])
		self.assertEqual(q["utm_medium"], ["social"])
		self.assertEqual(q["utm_campaign"], ["oct"])
		self.assertEqual(q["utm_content"], ["SP-2026-00001"])

	def test_existing_params_kept_and_old_utm_replaced(self):
		url = at.build_tracking_url(
			"https://orderjarz.com/shop?cat=jars&utm_source=old", "facebook", "social", "c", "SP-1"
		)
		q = parse_qs(urlparse(url).query)
		self.assertEqual(q["cat"], ["jars"])
		self.assertEqual(q["utm_source"], ["facebook"])
		self.assertEqual(urlparse(url).path, "/shop")

	def test_missing_name_gives_empty(self):
		self.assertEqual(at.build_tracking_url("https://x.com", "instagram", "social", "c", None), "")
		self.assertEqual(at.build_tracking_url("", "instagram", "social", "c", "SP-1"), "")

	def test_scheme_added_and_empty_campaign_skipped(self):
		url = at.build_tracking_url("orderjarz.com", "instagram", "social", "", "SP-1")
		self.assertTrue(url.startswith("https://orderjarz.com"))
		self.assertNotIn("utm_campaign", url)


class PromoTokens(unittest.TestCase):
	def test_case_and_separators(self):
		for value in ("jar10", "JAR10, OTHER", "other;jar10", '["jar10", "x"]', "x | jar10", "a\njar10"):
			self.assertTrue(at.promo_matches("Jar10", value), value)

	def test_substring_is_not_a_match(self):
		self.assertFalse(at.promo_matches("JAR10", "JAR100"))
		self.assertFalse(at.promo_matches("JAR10", "XJAR10,JAR10X"))
		self.assertFalse(at.promo_matches("JAR", "JAR-10"))

	def test_empty(self):
		self.assertFalse(at.promo_matches("", "JAR10"))
		self.assertFalse(at.promo_matches("JAR10", None))
		self.assertEqual(at.parse_promo_codes("[]"), set())

	def test_hyphen_underscore_kept(self):
		self.assertEqual(at.parse_promo_codes("A-1, b_2"), {"A-1", "B_2"})


class PostMatching(unittest.TestCase):
	PUB = datetime(2026, 10, 10, 20, 30)

	def match(self, invoices, promo="JAR10", days=7):
		return at.match_post_invoices(invoices, "SP-1", promo, self.PUB, days)

	def test_window_boundaries(self):
		rows = [
			inv("before", date(2026, 10, 9), promo="JAR10"),
			inv("first", date(2026, 10, 10), promo="JAR10"),
			inv("last", date(2026, 10, 17), promo="JAR10"),
			inv("after", date(2026, 10, 18), promo="JAR10"),
		]
		self.assertEqual([m["name"] for m in self.match(rows)], ["first", "last"])

	def test_link_wins_and_counts_once(self):
		rows = [inv("a", date(2026, 10, 11), content="SP-1", promo="JAR10")]
		got = self.match(rows)
		self.assertEqual(len(got), 1)
		self.assertEqual(got[0]["rule"], "link")

	def test_either_rule(self):
		rows = [
			inv("p", date(2026, 10, 11), promo="jar10"),
			inv("l", date(2026, 10, 12), content="SP-1"),
			inv("n", date(2026, 10, 12), content="SP-2", promo="JAR100"),
		]
		self.assertEqual({m["name"]: m["rule"] for m in self.match(rows)}, {"p": "promo code", "l": "link"})

	def test_no_promo_code_on_post(self):
		rows = [inv("p", date(2026, 10, 11), promo="JAR10")]
		self.assertEqual(self.match(rows, promo=None), [])

	def test_string_dates(self):
		rows = [inv("p", "2026-10-11", promo="JAR10")]
		self.assertEqual(len(at.match_post_invoices(rows, "SP-1", "JAR10", "2026-10-10 20:00:00", 7)), 1)

	def test_zero_window_is_publish_day_only(self):
		rows = [inv("a", date(2026, 10, 10), content="SP-1"), inv("b", date(2026, 10, 11), content="SP-1")]
		self.assertEqual([m["name"] for m in self.match(rows, days=0)], ["a"])


class AdMatching(unittest.TestCase):
	def test_content_or_id_and_window(self):
		rows = [
			inv("c", date(2026, 10, 5), content="999"),
			inv("i", date(2026, 10, 6), uid="999"),
			inv("late", date(2026, 10, 20), content="999"),
			inv("other", date(2026, 10, 6), content="998"),
		]
		got = at.match_ad_invoices(rows, "999", date(2026, 10, 1), date(2026, 10, 10), 7)
		self.assertEqual([m["name"] for m in got], ["c", "i"])
		self.assertTrue(all(m["rule"] == "ad" for m in got))

	def test_window_end_inclusive(self):
		rows = [inv("x", date(2026, 10, 17), content="999"), inv("y", date(2026, 10, 18), content="999")]
		got = at.match_ad_invoices(rows, "999", date(2026, 10, 1), date(2026, 10, 10), 7)
		self.assertEqual([m["name"] for m in got], ["x"])

	def test_no_ad_id(self):
		rows = [inv("x", date(2026, 10, 2), content="")]
		self.assertEqual(at.match_ad_invoices(rows, "", "2026-10-01", None, 7), [])


class Summary(unittest.TestCase):
	def test_detail_and_totals(self):
		rules = ["promo code"] * 5 + ["link"] * 3
		matches = [{"name": str(i), "revenue": 50, "rule": r} for i, r in enumerate(rules)]
		s = at.summarize(matches, spend=400)
		self.assertEqual(s["attributed_orders"], 8)
		self.assertEqual(s["attributed_revenue"], 400)
		self.assertEqual(s["cost_per_order"], 50)
		self.assertEqual(s["attribution_detail"], "5 by promo code, 3 by link")

	def test_zero_division(self):
		self.assertEqual(at.safe_cost_per_order(100, 0), 0.0)
		self.assertEqual(at.safe_cost_per_order(0, 5), 0.0)
		s = at.summarize([], spend=100)
		self.assertEqual((s["attributed_orders"], s["cost_per_order"], s["attribution_detail"]), (0, 0.0, ""))

	def test_dedupe_total(self):
		post = [{"name": "A", "revenue": 100, "rule": "link"}, {"name": "B", "revenue": 50, "rule": "link"}]
		ad = [{"name": "B", "revenue": 50, "rule": "ad"}, {"name": "C", "revenue": 25, "rule": "ad"}]
		self.assertEqual(at.dedupe_total(post, ad), {"orders": 3, "revenue": 175.0})
		self.assertEqual(at.dedupe_total(), {"orders": 0, "revenue": 0})


if __name__ == "__main__":
	unittest.main()
