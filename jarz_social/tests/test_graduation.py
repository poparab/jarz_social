"""Graduation ranking and the report aggregations. No site needed."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from jarz_social.jarz_social.report.best_time_to_post import best_time_to_post
from jarz_social.jarz_social.report.trial_reel_scorecard import trial_reel_scorecard
from jarz_social.services import graduation
from jarz_social.tests import test_insights


def row(name, spr, shares=0, reach=0, **kw):
	return {"name": name, "shares_per_reach": spr, "shares": shares, "reach": reach, **kw}


class RankTests(unittest.TestCase):
	def test_top_n_graduate_rest_not_selected(self):
		out = graduation.rank_week([row("a", 1), row("b", 3), row("c", 2), row("d", 0.5)], 2)
		self.assertEqual([r["name"] for r in out], ["b", "c", "a", "d"])
		self.assertEqual([r["graduation_rank"] for r in out], [1, 2, 3, 4])
		self.assertEqual(
			[r["graduation_flag"] for r in out], ["Graduate", "Graduate", "Not selected", "Not selected"]
		)

	def test_tie_break_shares_then_reach(self):
		out = graduation.rank_week(
			[row("a", 2, shares=10, reach=500), row("b", 2, shares=20, reach=1000), row("c", 2, shares=10, reach=900)],
			1,
		)
		self.assertEqual([r["name"] for r in out], ["b", "c", "a"])

	def test_fewer_reels_than_n(self):
		out = graduation.rank_week([row("a", 1)], 2)
		self.assertEqual(out[0]["graduation_flag"], "Graduate")

	def test_empty_and_zero_n(self):
		self.assertEqual(graduation.rank_week([], 2), [])
		self.assertEqual(graduation.rank_week([row("a", 1)], 0)[0]["graduation_flag"], "Not selected")

	def test_does_not_mutate_input(self):
		src = [row("a", 1)]
		graduation.rank_week(src, 1)
		self.assertNotIn("graduation_rank", src[0])

	def test_iso_week_grouping(self):
		rows = [
			{"slot_time": datetime(2026, 10, 19, 10)},  # Monday, W43
			{"slot_time": datetime(2026, 10, 25, 22)},  # Sunday, W43
			{"slot_time": datetime(2026, 10, 26, 10)},  # Monday, W44
		]
		weeks = graduation.group_by_week(rows)
		self.assertEqual(sorted(weeks), [(2026, 43), (2026, 44)])
		self.assertEqual(len(weeks[(2026, 43)]), 2)

	def test_alert_text(self):
		ranked = graduation.rank_week(
			[row("a", 2.5, title="Mango", permalink="https://ig/p/a"), row("b", 1, title="Kiwi", permalink="x")], 1
		)
		subject, msg = graduation.build_alert((2026, 43), ranked)
		self.assertIn("W43", subject)
		self.assertIn("1. Mango - https://ig/p/a - shares/reach 2.50%", msg)
		self.assertNotIn("Kiwi", msg)
		self.assertIn("Graduate these in the Instagram app, then tick Graduated done", msg)


class RunDailyTests(unittest.TestCase):
	NOW = datetime(2026, 10, 30, 9, 0)

	def _reel(self, name, slot, pub, spr, status="Published", flag=None):
		return {
			"name": name, "title": name, "slot_time": slot, "status": status, "published_at": pub,
			"ig_permalink": f"https://ig/{name}", "graduation_flag": flag, "shares_per_reach": spr,
			"shares": 1, "reach": 100,
		}

	def _run(self, reels, results=()):
		fr = MagicMock()
		cfg = {"graduation_day": 7, "graduation_top_n": 2}
		fr.get_single.return_value = MagicMock(get=lambda k: cfg[k])
		fr.get_all.side_effect = [reels, list(results)]
		with patch.object(graduation, "frappe", fr), patch.object(
			graduation, "now_datetime", return_value=self.NOW
		), patch.object(graduation, "_alert") as al:
			flagged = graduation.run_daily()
		return flagged, fr, al

	def test_ranks_aged_week_and_alerts_once(self):
		reels = [
			self._reel("a", datetime(2026, 10, 19, 10), datetime(2026, 10, 19, 10), 1),
			self._reel("b", datetime(2026, 10, 20, 10), datetime(2026, 10, 20, 10), 3),
			self._reel("c", datetime(2026, 10, 21, 10), datetime(2026, 10, 21, 10), 2),
		]
		flagged, fr, al = self._run(reels)
		self.assertEqual(flagged, ["b", "c", "a"])
		al.assert_called_once()
		flags = {c[0][1]: c[0][2]["graduation_flag"] for c in fr.db.set_value.call_args_list}
		self.assertEqual(flags, {"b": "Graduate", "c": "Graduate", "a": "Not selected"})

	def test_young_reel_holds_the_whole_week(self):
		reels = [
			self._reel("a", datetime(2026, 10, 26, 10), datetime(2026, 10, 26, 10), 1),
			self._reel("b", datetime(2026, 10, 28, 10), datetime(2026, 10, 28, 10), 3),
		]
		flagged, _fr, al = self._run(reels)
		self.assertEqual(flagged, [])
		al.assert_not_called()

	def test_scheduled_reel_holds_the_week(self):
		reels = [
			self._reel("a", datetime(2026, 10, 19, 10), datetime(2026, 10, 19, 10), 1),
			self._reel("b", datetime(2026, 10, 24, 10), None, 0, status="Scheduled"),
		]
		flagged, _fr, _al = self._run(reels)
		self.assertEqual(flagged, [])

	def test_already_flagged_not_touched(self):
		reels = [self._reel("a", datetime(2026, 10, 19, 10), datetime(2026, 10, 19, 10), 1, flag="Graduate")]
		flagged, _fr, al = self._run(reels)
		self.assertEqual(flagged, [])
		al.assert_not_called()

	def test_7d_result_preferred_over_summary(self):
		reels = [
			self._reel("a", datetime(2026, 10, 19, 10), datetime(2026, 10, 19, 10), 9),
			self._reel("b", datetime(2026, 10, 20, 10), datetime(2026, 10, 20, 10), 1),
		]
		results = [
			{"social_post": "a", "age_bucket": "7d", "shares_per_reach": 0.1, "shares": 1, "reach": 10},
			{"social_post": "b", "age_bucket": "7d", "shares_per_reach": 5, "shares": 1, "reach": 10},
		]
		flagged, _fr, _al = self._run(reels, results)
		self.assertEqual(flagged, ["b", "a"])


class ReportTests(unittest.TestCase):
	def test_best_time_aggregate(self):
		rows = [
			{"slot_time": datetime(2026, 10, 19, 19, 5), "reach": 100, "shares_per_reach": 1},
			{"slot_time": datetime(2026, 10, 26, 19, 30), "reach": 300, "shares_per_reach": 3},
			{"slot_time": datetime(2026, 10, 26, 19, 45), "reach": 200, "shares_per_reach": 2},
			{"slot_time": datetime(2026, 10, 21, 8, 0), "reach": 50, "shares_per_reach": 0},
		]
		out = best_time_to_post.aggregate(rows)
		cell = next(r for r in out if r["weekday"] == "Monday" and r["hour"] == "19:00")
		self.assertEqual((cell["posts"], cell["median_reach"], cell["median_spr"]), (3, 200, 2))
		self.assertEqual(len(out), 2)
		self.assertEqual(len(best_time_to_post.aggregate(rows, min_posts=2)), 1)

	def test_scorecard_rows_and_week(self):
		out = trial_reel_scorecard.build_rows(
			[{"name": "SP-1", "title": "t", "slot_time": datetime(2026, 10, 19, 10), "reach": 5, "ad_roas": 2.1}]
		)
		self.assertEqual(out[0]["week"], "2026-W43")
		self.assertEqual(out[0]["ad_roas"], 2.1)
		self.assertEqual(out[0]["ad_spend"], 0)
		self.assertEqual(trial_reel_scorecard.week_start("2026-10-22").isoformat(), "2026-10-19")
		self.assertEqual(len(trial_reel_scorecard.get_columns()), len(out[0]) - 0)


if __name__ == "__main__":
	unittest.main()
