"""Results pull: buckets, metric parsing, drop-and-retry, one row per post per bucket. No site needed."""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import insights, meta_client

REEL_PAYLOAD = {
	"data": [
		{"name": "reach", "values": [{"value": 1000}]},
		{"name": "views", "values": [{"value": 2500}]},
		{"name": "shares", "values": [{"value": 25}]},
		{"name": "saved", "values": [{"value": 10}]},
		{"name": "likes", "values": [{"value": 80}]},
		{"name": "comments", "values": [{"value": 4}]},
		{"name": "ig_reels_avg_watch_time", "values": [{"value": 5400}]},
		{"name": "ig_reels_video_view_total_time", "values": [{"value": 9000000}]},
		{"name": "reels_skip_rate", "total_value": {"value": 31.5}},
	]
}


class BucketTests(unittest.TestCase):
	def test_too_young(self):
		self.assertIsNone(insights.bucket_for(10, []))

	def test_in_window(self):
		self.assertEqual(insights.bucket_for(24, []), "24h")
		self.assertEqual(insights.bucket_for(70, ["24h"]), "3d")
		self.assertEqual(insights.bucket_for(170, ["24h", "3d"]), "7d")

	def test_window_edges(self):
		self.assertEqual(insights.bucket_for(20, []), "24h")
		self.assertEqual(insights.bucket_for(36, []), "24h")
		self.assertEqual(insights.bucket_for(160, ["24h", "3d"]), "7d")
		self.assertEqual(insights.bucket_for(200, ["24h", "3d"]), "7d")

	def test_never_twice(self):
		self.assertIsNone(insights.bucket_for(24, ["24h"]))
		self.assertIsNone(insights.bucket_for(170, ["24h", "3d", "7d"]))

	def test_gap_between_windows_waits(self):
		self.assertIsNone(insights.bucket_for(50, ["24h"]))

	def test_missed_bucket_pulled_late(self):
		self.assertEqual(insights.bucket_for(50, []), "24h")
		self.assertEqual(insights.bucket_for(120, ["24h"]), "3d")
		self.assertEqual(insights.bucket_for(205, ["24h", "3d"]), "7d")

	def test_in_window_beats_late(self):
		self.assertEqual(insights.bucket_for(70, []), "3d")


class ParseTests(unittest.TestCase):
	def test_parse_values_and_total_value(self):
		m = insights.parse_insights(REEL_PAYLOAD)
		self.assertEqual(m["reach"], 1000)
		self.assertEqual(m["reels_skip_rate"], 31.5)

	def test_parse_empty_and_junk(self):
		self.assertEqual(insights.parse_insights(None), {})
		self.assertEqual(
			insights.parse_insights({"data": [{"name": "x", "values": [{"value": {"a": 1}}]}]}), {}
		)

	def test_ig_fields(self):
		f = insights.ig_fields(insights.parse_insights(REEL_PAYLOAD))
		self.assertEqual(f["saves"], 10)
		self.assertEqual(f["comments_count"], 4)
		self.assertEqual(f["avg_watch_time_ms"], 5400)
		self.assertEqual(f["total_watch_time_ms"], 9000000)
		self.assertEqual(f["skip_rate"], 31.5)
		self.assertEqual(f["shares_per_reach"], 2.5)

	def test_shares_per_reach_zero_reach(self):
		self.assertEqual(insights.shares_per_reach(5, 0), 0.0)
		self.assertEqual(insights.shares_per_reach(None, None), 0.0)

	def test_no_skip_rate_when_absent(self):
		f = insights.ig_fields({"reach": 10, "shares": 1})
		self.assertNotIn("skip_rate", f)
		self.assertNotIn("avg_watch_time_ms", f)

	def test_fb_fields(self):
		self.assertEqual(
			insights.fb_fields({"post_media_view": 90, "post_impressions_unique": 40}),
			{"fb_views": 90, "fb_reach": 40},
		)

	def test_metric_lists_have_no_deprecated(self):
		for metrics in insights.IG_METRICS.values():
			for dead in ("plays", "impressions", "video_views"):
				self.assertNotIn(dead, metrics)
		self.assertNotIn("saved", insights.IG_METRICS["Story"])


class FetchTests(unittest.TestCase):
	def test_drops_named_metric_and_retries_once(self):
		err = meta_client.MetaAPIError("(#100) reels_skip_rate is not supported", code=100)
		calls = []

		def fake_get(path, params, token=None):
			calls.append(params["metric"])
			if len(calls) == 1:
				raise err
			return {"data": [{"name": "reach", "values": [{"value": 5}]}]}

		with patch.object(meta_client, "graph_get", fake_get):
			metrics, dropped = insights.fetch_metrics("123", ["reach", "reels_skip_rate"])
		self.assertEqual(dropped, ["reels_skip_rate"])
		self.assertEqual(calls, ["reach,reels_skip_rate", "reach"])
		self.assertEqual(metrics, {"reach": 5})

	def test_unnamed_100_drops_optional_tail(self):
		err = meta_client.MetaAPIError("(#100) unsupported request", code=100)
		calls = []

		def fake_get(path, params, token=None):
			calls.append(params["metric"].split(","))
			if len(calls) == 1:
				raise err
			return {"data": []}

		with patch.object(meta_client, "graph_get", fake_get):
			insights.fetch_metrics("123", insights.IG_METRICS["Reel"])
		self.assertIn("reach", calls[1])
		self.assertNotIn("reels_skip_rate", calls[1])

	def test_only_one_retry(self):
		err = meta_client.MetaAPIError("(#100) reach unsupported", code=100)
		with patch.object(meta_client, "graph_get", side_effect=err) as g:
			with self.assertRaises(meta_client.MetaAPIError):
				insights.fetch_metrics("123", ["reach", "views"])
		self.assertEqual(g.call_count, 2)

	def test_other_errors_propagate_without_retry(self):
		err = meta_client.MetaAPIError("boom", code=190)
		with patch.object(meta_client, "graph_get", side_effect=err) as g:
			with self.assertRaises(meta_client.MetaAPIError):
				insights.fetch_metrics("123", ["reach"])
		self.assertEqual(g.call_count, 1)


class DueTests(unittest.TestCase):
	NOW = datetime(2026, 10, 21, 12, 0)

	def _due(self, age_h, existing):
		post = {"name": "SP-1", "published_at": self.NOW - timedelta(hours=age_h)}
		with patch.object(insights.frappe, "get_all", return_value=[post]), patch.object(
			insights, "_existing_buckets", return_value=set(existing)
		):
			return insights.due_posts(self.NOW)

	def test_due_in_window(self):
		self.assertEqual(self._due(24, []), [("SP-1", "24h")])

	def test_not_due_when_bucket_has_row(self):
		self.assertEqual(self._due(24, ["24h"]), [])

	def test_pull_due_survives_a_failure(self):
		fr = MagicMock()
		with patch.object(insights, "due_posts", return_value=[("A", "24h"), ("B", "24h")]), patch.object(
			insights, "pull_post", side_effect=[RuntimeError("x"), "PR-2"]
		) as pp, patch.object(insights, "frappe", fr):
			insights.pull_due()
		self.assertEqual(pp.call_count, 2)
		fr.log_error.assert_called_once()


class PullPostTests(unittest.TestCase):
	def _post(self, **kw):
		d = dict(status="Published", ig_media_id="M1", post_type="Reel", fb_post_id=None)
		d.update(kw)
		p = MagicMock()
		p.get = lambda k, default=None: d.get(k, default)
		for k, v in d.items():
			setattr(p, k, v)
		return p

	def test_skip_when_bucket_exists(self):
		fr = MagicMock()
		fr.get_doc.return_value = self._post()
		with patch.object(insights, "frappe", fr), patch.object(
			insights, "_existing_buckets", return_value={"24h"}
		), patch.object(insights, "fetch_metrics") as fm:
			self.assertIsNone(insights.pull_post("SP-1", "24h"))
		fm.assert_not_called()

	def test_writes_row_and_summary(self):
		fr = MagicMock()
		fr.get_doc.side_effect = [self._post(), MagicMock(name="row")]
		with patch.object(insights, "frappe", fr), patch.object(
			insights, "_existing_buckets", return_value=set()
		), patch.object(insights, "fetch_metrics", return_value=(insights.parse_insights(REEL_PAYLOAD), [])):
			insights.pull_post("SP-1", "24h")
		doc = fr.get_doc.call_args_list[1][0][0]
		self.assertEqual(doc["age_bucket"], "24h")
		self.assertEqual(doc["shares_per_reach"], 2.5)
		summary = fr.db.set_value.call_args[0][2]
		self.assertEqual(summary["reach"], 1000)
		self.assertIn("results_updated_at", summary)

	def test_fb_failure_does_not_fail_pull(self):
		fr = MagicMock()
		fr.get_doc.side_effect = [self._post(fb_post_id="P_1"), MagicMock()]
		calls = [(insights.parse_insights(REEL_PAYLOAD), []), RuntimeError("fb down")]
		with patch.object(insights, "frappe", fr), patch.object(
			insights, "_existing_buckets", return_value=set()
		), patch.object(insights, "_page_token", return_value="t"), patch.object(
			insights, "fetch_metrics", side_effect=calls
		):
			insights.pull_post("SP-1", "manual")
		self.assertIn("fb_error", fr.get_doc.call_args_list[1][0][0]["raw"])


if __name__ == "__main__":
	unittest.main()
