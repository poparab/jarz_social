"""Creative Scorecard: hook extraction, score formula, row building. No site needed."""

from __future__ import annotations

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.report.creative_scorecard import creative_scorecard as cs


class HookTests(unittest.TestCase):
	def test_first_non_empty_line(self):
		self.assertEqual(cs.hook_of("\n\n  Mango season  \nsecond line"), "Mango season")

	def test_emoji_kept(self):
		self.assertEqual(
			cs.hook_of("\U0001f347 Tiramisu jar is back \U0001f525\nbuy"),
			"\U0001f347 Tiramisu jar is back \U0001f525",
		)

	def test_arabic_rtl_with_direction_marks(self):
		text = "تيراميسو جديد"
		self.assertEqual(cs.hook_of("‏" + text + "‏\nx"), text)

	def test_empty_and_none(self):
		self.assertEqual(cs.hook_of(None), "")
		self.assertEqual(cs.hook_of(""), "")
		self.assertEqual(cs.hook_of("  \n ‏ \n"), "")

	def test_truncates_at_80_characters(self):
		out = cs.hook_of("م" * 200)
		self.assertEqual(len(out), 80)
		self.assertTrue(out.endswith("…"))
		self.assertEqual(cs.hook_of("a" * 80), "a" * 80)


class ScoreTests(unittest.TestCase):
	def test_percentile_rank(self):
		self.assertEqual(cs.percentile_rank(5, [5]), 50)
		self.assertEqual(cs.percentile_rank(3, [1, 2, 3, 4]), 62.5)
		self.assertEqual(cs.percentile_rank(1, [1, 2, 3, 4]), 12.5)
		self.assertEqual(cs.percentile_rank(1, []), 0)

	def test_blend_weights(self):
		self.assertEqual(cs.blend(100, 0, None), 60.0)
		self.assertEqual(cs.blend(0, 100, None), 40.0)
		self.assertEqual(cs.blend(100, 100, 100), 100.0)
		self.assertEqual(cs.blend(0, 0, 100), 40.0)
		self.assertEqual(cs.blend(100, 0, 0), 35.0)

	def _row(self, spr, saves, spend=0, cost=0):
		return {"shares_per_reach": spr, "saves_rate": saves, "paid_spend": spend, "cost_per_order": cost}

	def test_organic_ranking_orders_rows(self):
		low, high, mid = cs.score_rows([self._row(1, 1), self._row(3, 3), self._row(2, 2)])
		self.assertEqual((low, mid, high), (16.7, 50.0, 83.3))

	def test_cheaper_orders_score_higher_and_no_orders_score_zero_on_cost(self):
		rows = [
			self._row(1, 1, spend=100, cost=20),
			self._row(1, 1, spend=100, cost=60),
			self._row(1, 1, spend=100, cost=0),  # spent, no order
		]
		a, b, c = cs.score_rows(rows)
		self.assertGreater(a, b)
		self.assertGreater(b, c)
		self.assertEqual(c, round(0.35 * 50 + 0.25 * 50, 1))

	def test_single_and_empty(self):
		self.assertEqual(cs.score_rows([]), [])
		self.assertEqual(cs.score_rows([self._row(0, 0)]), [50.0])


class BuildTests(unittest.TestCase):
	def test_build_rows_merges_ads_and_cost_per_order(self):
		posts = [
			{
				"name": "SP-1",
				"title": "A",
				"caption": "Hook A\nbody",
				"reach": 1000,
				"saves": 50,
				"shares": 20,
				"shares_per_reach": 2.0,
				"avg_watch_time_ms": 4500,
				"ad_spend": 300,
				"attributed_orders": 6,
				"attributed_revenue": 1800,
				"ad_roas": 3.0,
				"ad_purchases": 9,
			},
			{"name": "SP-2", "title": "B", "caption": None, "reach": 0, "shares_per_reach": 0},
		]
		ads = {"SP-1": {"spend": 300, "impressions": 10000, "clicks": 150, "video_plays": 3000}}
		rows = {r["post"]: r for r in cs.build_rows(posts, ads)}
		r = rows["SP-1"]
		self.assertEqual(r["hook"], "Hook A")
		self.assertEqual(r["saves_rate"], 5.0)
		self.assertEqual(r["avg_watch_s"], 4.5)
		self.assertEqual(r["ad_ctr"], 1.5)
		self.assertEqual(r["ad_hook_rate"], 30.0)
		self.assertEqual(r["cost_per_order"], 50.0)
		self.assertEqual(rows["SP-2"]["cost_per_order"], 0.0)  # no spend / no attribution columns
		self.assertGreater(r["score"], rows["SP-2"]["score"])

	def test_total_row_recomputes_ratios(self):
		posts = [
			{
				"name": "SP-1",
				"reach": 100,
				"ad_spend": 100,
				"attributed_orders": 2,
				"attributed_revenue": 500,
			},
			{
				"name": "SP-2",
				"reach": 300,
				"ad_spend": 200,
				"attributed_orders": 1,
				"attributed_revenue": 100,
			},
		]
		ads = {
			"SP-1": {"spend": 100, "impressions": 1000, "clicks": 10, "video_plays": 0},
			"SP-2": {"spend": 200, "impressions": 3000, "clicks": 60, "video_plays": 0},
		}
		total = cs.total_row(cs.build_rows(posts, ads))
		self.assertEqual(total["reach"], 400)
		self.assertEqual(total["paid_spend"], 300)
		self.assertEqual(total["ad_ctr"], 1.75)  # 70 / 4000, not the mean of 1.0 and 2.0
		self.assertEqual(total["cost_per_order"], 100.0)
		self.assertEqual(total["erp_revenue"], 600)

	def test_columns_use_currency(self):
		cols = {c["fieldname"]: c for c in cs.get_columns("USD")}
		self.assertEqual(cols["paid_spend"]["options"], "USD")
		self.assertEqual(cols["score"]["fieldname"], "score")


if __name__ == "__main__":
	unittest.main()
