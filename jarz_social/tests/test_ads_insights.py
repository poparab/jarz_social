"""Site-less tests for services/ads_insights.py (pure parsing, rollup, matching, paging, rate limit)."""

from __future__ import annotations

import json
import sys
import types
import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

try:
	from jarz_social.services import ads_insights as ai
except ImportError:  # package not importable (run from elsewhere): load by path
	import importlib.util
	from pathlib import Path

	path = Path(__file__).resolve().parents[1] / "services" / "ads_insights.py"
	spec = importlib.util.spec_from_file_location("ads_insights_under_test", path)
	ai = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(ai)


class MetaAPIError(Exception):
	"""Stand-in with the same class name and attributes as meta_client.MetaAPIError."""

	def __init__(self, message, code=None, subcode=None, fbtrace_id=None, http_status=None):
		super().__init__(message)
		self.code, self.subcode, self.fbtrace_id, self.http_status = code, subcode, fbtrace_id, http_status


# Shaped like a real Meta response for level=ad&time_increment=1
INSIGHT_ROW = {
	"ad_id": "120210000000001",
	"ad_name": "Tiramisu reel",
	"spend": "250.50",
	"impressions": "10000",
	"reach": "8000",
	"frequency": "1.25",
	"clicks": "300",
	"inline_link_clicks": "180",
	"ctr": "3.0",
	"actions": [
		{"action_type": "link_click", "value": "180"},
		{"action_type": "video_view", "value": "2500"},
		{"action_type": "purchase", "value": "4"},
		{"action_type": "omni_purchase", "value": "5"},
		{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "7"},
	],
	"action_values": [
		{"action_type": "purchase", "value": "900"},
		{"action_type": "omni_purchase", "value": "1000.00"},
	],
	"video_play_actions": [{"action_type": "video_view", "value": "9000"}],
	"video_thruplay_watched_actions": [{"action_type": "video_view", "value": "500"}],
	"video_p25_watched_actions": [{"action_type": "video_view", "value": "1500"}],
	"video_p50_watched_actions": [{"action_type": "video_view", "value": "900"}],
	"video_p75_watched_actions": [{"action_type": "video_view", "value": "600"}],
	"video_p100_watched_actions": [{"action_type": "video_view", "value": "300"}],
	"video_avg_time_watched_actions": [{"action_type": "video_view", "value": "6.2"}],
	"date_start": "2026-10-19",
	"date_stop": "2026-10-19",
}

AD_NODE = {
	"id": "120210000000001",
	"name": "Tiramisu reel",
	"status": "ACTIVE",
	"effective_status": "ACTIVE",
	"created_time": "2026-10-01T09:00:00+0300",
	"campaign": {"id": "c1", "name": "Oct Sales", "objective": "OUTCOME_SALES"},
	"adset": {"id": "s1", "name": "Cairo 18-45"},
	"creative": {
		"id": "cr1",
		"object_type": "VIDEO",
		"thumbnail_url": "https://scontent.example/t.jpg",
		"effective_instagram_media_id": "17900000000000001",
		"effective_object_story_id": "111222_333444",
	},
}


class ParseTests(unittest.TestCase):
	def test_parse_actions_first_key_wins_no_double_count(self):
		self.assertEqual(ai.parse_actions(INSIGHT_ROW["actions"], ai.PURCHASE_KEYS), 5)
		self.assertEqual(ai.parse_actions(INSIGHT_ROW["action_values"], ai.PURCHASE_KEYS), 1000.0)

	def test_parse_actions_fallbacks_and_empty(self):
		acts = [{"action_type": "offsite_conversion.fb_pixel_purchase", "value": "3"}]
		self.assertEqual(ai.parse_actions(acts, ai.PURCHASE_KEYS), 3)
		self.assertEqual(ai.parse_actions(None, ai.PURCHASE_KEYS), 0)
		self.assertEqual(ai.parse_actions([], ai.PURCHASE_KEYS), 0)
		self.assertEqual(ai.parse_actions([{"action_type": "x", "value": "1"}], ai.PURCHASE_KEYS), 0)

	def test_map_daily_row(self):
		r = ai.map_daily_row(INSIGHT_ROW)
		self.assertEqual((r["ad_id"], r["date"]), ("120210000000001", "2026-10-19"))
		self.assertEqual(r["purchases"], 5)
		self.assertEqual(r["purchase_value"], 1000.0)
		self.assertEqual(r["messaging_conversations"], 7)
		self.assertEqual(r["video_plays_3s"], 2500)
		self.assertEqual(r["thruplays"], 500)
		self.assertEqual(r["video_p100"], 300)
		self.assertAlmostEqual(r["avg_watch_time_s"], 6.2)
		self.assertAlmostEqual(r["ctr"], 3.0)
		self.assertAlmostEqual(r["cpm"], 25.05)
		self.assertEqual(r["link_clicks"], 180)
		self.assertIn("omni_purchase", r["raw_actions"])

	def test_map_daily_row_no_video_no_actions(self):
		r = ai.map_daily_row({"ad_id": "9", "date_start": "2026-10-01", "spend": "0", "impressions": "0"})
		self.assertEqual((r["purchases"], r["thruplays"], r["ctr"], r["cpm"]), (0, 0, 0, 0))

	def test_map_ad(self):
		a = ai.map_ad(AD_NODE)
		self.assertEqual(a["instagram_media_id"], "17900000000000001")
		self.assertEqual(a["fb_post_id"], "111222_333444")
		self.assertEqual(a["creative_type"], "video")
		self.assertEqual(a["campaign_name"], "Oct Sales")
		self.assertEqual(a["created_time"], "2026-10-01 09:00:00")


class StructureTests(unittest.TestCase):
	"""The account structure the paid rulebook reads comes in the same ads call (nested campaign and ad set fields)."""

	NODE = {
		**AD_NODE,
		"campaign": {"id": "c1", "name": "WIN - scale", "objective": "OUTCOME_SALES", "effective_status": "ACTIVE", "daily_budget": "250000", "created_time": "2026-11-14T09:00:00+0200"},
		"adset": {
			"id": "s1", "name": "WIN_R1", "effective_status": "ACTIVE", "daily_budget": "50000", "daily_min_spend_target": "15000",
			"learning_stage_info": {"status": "LEARNING", "attribution_windows": ["7d_click"]}, "start_time": "2026-11-21T00:00:00+0200", "created_time": "2026-11-20T18:30:00+0200",
		},
	}

	def test_the_ads_call_asks_for_the_structure_fields(self):
		for field in ("effective_status", "daily_budget", "daily_min_spend_target", "learning_stage_info", "start_time"):
			self.assertIn(field, ai.AD_FIELDS)
		self.assertEqual(ai.AD_FIELDS.count("created_time"), 3)  # the ad, its campaign and its ad set

	def test_budgets_come_in_minor_units_and_times_as_local_strings(self):
		a = ai.map_ad(self.NODE)
		self.assertEqual((a["campaign_budget"], a["adset_budget"], a["adset_min_spend"]), (2500.0, 500.0, 150.0))
		self.assertEqual((a["campaign_status"], a["adset_status"], a["adset_learning"]), ("ACTIVE", "ACTIVE", "LEARNING"))
		self.assertEqual(a["campaign_created_time"], "2026-11-14 09:00:00")
		self.assertEqual((a["adset_start_time"], a["adset_created_time"]), ("2026-11-21 00:00:00", "2026-11-20 18:30:00"))

	def test_a_node_without_the_structure_maps_to_blanks_not_errors(self):
		a = ai.map_ad(AD_NODE)
		self.assertEqual((a["campaign_budget"], a["adset_budget"], a["adset_learning"], a["adset_start_time"], a["campaign_created_time"]), (0.0, 0.0, "", None, None))
		self.assertEqual(a["created_time"], "2026-10-01 09:00:00")  # the old fields are unchanged


class RollupTests(unittest.TestCase):
	def test_ratios_from_sums_not_average_of_ratios(self):
		rows = [
			{"date": "2026-10-01", "spend": 100, "impressions": 1000, "clicks": 10, "video_plays_3s": 100, "thruplays": 50, "purchases": 1, "purchase_value": 300, "reach": 900, "messaging_conversations": 2},
			{"date": "2026-10-02", "spend": 300, "impressions": 9000, "clicks": 270, "video_plays_3s": 900, "thruplays": 150, "purchases": 3, "purchase_value": 600, "reach": 8000, "messaging_conversations": 2},
			{"date": "2026-10-03", "spend": 0, "impressions": 5, "clicks": 0},
		]
		t = ai.rollup(rows)
		self.assertEqual(t["spend"], 400)
		self.assertAlmostEqual(t["ctr"], 280 / 10005 * 100)  # not mean(1%, 3%) = 2%
		self.assertAlmostEqual(t["cpm"], 400 / 10005 * 1000)
		self.assertAlmostEqual(t["hook_rate"], 1000 / 10005 * 100)
		self.assertAlmostEqual(t["hold_rate"], 200 / 1000 * 100)
		self.assertAlmostEqual(t["roas"], 900 / 400)
		self.assertAlmostEqual(t["cost_per_purchase"], 100)
		self.assertAlmostEqual(t["cost_per_message"], 100)
		self.assertEqual(t["first_spend_date"], "2026-10-01")
		self.assertEqual(t["last_spend_date"], "2026-10-02")

	def test_empty_rollup_is_zero_not_error(self):
		t = ai.rollup([])
		self.assertEqual((t["spend"], t["roas"], t["ctr"], t["hold_rate"]), (0, 0, 0, 0))
		self.assertIsNone(t["first_spend_date"])

	def test_idempotent_same_rows(self):
		rows = [ai.map_daily_row(INSIGHT_ROW)]
		self.assertEqual(ai.rollup(rows), ai.rollup(list(rows)))

	def test_aggregate_by_ad(self):
		out = ai.aggregate_by_ad([{"ad_id": "a", "spend": 1}, {"ad_id": "b", "spend": 2}, {"ad_id": "a", "spend": 3}])
		self.assertEqual((out["a"]["spend"], out["b"]["spend"]), (4, 2))

	def test_post_paid_totals(self):
		t = ai.post_paid_totals([{"spend": 100, "purchases": 1, "purchase_value": 250}, {"spend": 50, "purchases": 2, "purchase_value": 50}])
		self.assertEqual((t["ad_count"], t["ad_spend"], t["ad_purchases"], t["ad_purchase_value"]), (2, 150, 3, 300))
		self.assertAlmostEqual(t["ad_roas"], 2.0)
		self.assertEqual(ai.post_paid_totals([])["ad_roas"], 0)


class MatchTests(unittest.TestCase):
	def test_instagram_media_id_first(self):
		ad = ai.map_ad(AD_NODE)
		self.assertEqual(ai.match_post(ad, {"17900000000000001": "SP-1"}, {"333444": "SP-2"}), ("SP-1", "instagram_media_id"))

	def test_falls_back_to_fb_post_id_bare_or_full(self):
		ad = ai.map_ad(AD_NODE)
		self.assertEqual(ai.match_post(ad, {}, {"333444": "SP-2"}), ("SP-2", "fb_post_id"))
		self.assertEqual(ai.match_post(ad, {}, {"111222_333444": "SP-3"}), ("SP-3", "fb_post_id"))

	def test_no_false_suffix_match(self):
		ad = {"fb_post_id": "111222_1333444"}
		self.assertEqual(ai.match_post(ad, {}, {"333444": "SP-2"}), (None, ""))

	def test_no_match(self):
		self.assertEqual(ai.match_post({"instagram_media_id": "", "fb_post_id": ""}, {"": "x"}, {"": "y"}), (None, ""))


class PagingAndRateLimitTests(unittest.TestCase):
	def test_paged_follows_cursor_until_no_next(self):
		pages = [
			{"data": [{"id": 1}], "paging": {"cursors": {"after": "A"}, "next": "https://x"}},
			{"data": [{"id": 2}], "paging": {"cursors": {"after": "B"}, "next": "https://y"}},
			{"data": [{"id": 3}], "paging": {"cursors": {"after": "C"}}},
		]
		calls = []

		def fake_get(path, params, token=None):
			calls.append(dict(params))
			return pages[len(calls) - 1]

		mc = mock.Mock(graph_get=fake_get)
		with mock.patch.object(ai, "_mc", return_value=mc):
			out = list(ai._paged("act_1/ads", {"fields": "id"}, "tok"))
		self.assertEqual([r["id"] for r in out], [1, 2, 3])
		self.assertEqual([c.get("after") for c in calls], [None, "A", "B"])

	def test_fetch_ads_halves_page_size_on_too_much_data(self):
		calls = []

		def fake_get(path, params, token=None):
			calls.append(dict(params))
			if int(params["limit"]) > 20:
				raise MetaAPIError("Please reduce the amount of data you're asking for", code=1, http_status=500)
			if params.get("after") is None:
				return {"data": [{"id": 1}], "paging": {"cursors": {"after": "A"}, "next": "https://x"}}
			return {"data": [{"id": 2}], "paging": {"cursors": {"after": "B"}}}

		mc = mock.Mock(graph_get=fake_get)
		with mock.patch.object(ai, "_mc", return_value=mc):
			out = ai.fetch_ads("act_1", "tok")
		self.assertEqual([r["id"] for r in out], [1, 2])
		self.assertEqual([c["limit"] for c in calls], [50, 25, 12, 12])
		self.assertEqual(calls[-1].get("after"), "A")

	def test_fetch_ads_gives_up_at_min_page_size(self):
		mc = mock.Mock(graph_get=mock.Mock(side_effect=MetaAPIError("Please reduce the amount of data", code=1, http_status=500)))
		with mock.patch.object(ai, "_mc", return_value=mc):
			with self.assertRaises(MetaAPIError):
				ai.fetch_ads("act_1", "tok")
		self.assertEqual(mc.graph_get.call_args.args[1]["limit"], 5)

	def test_fetch_ads_reads_again_without_the_structure_fields_when_meta_refuses_them(self):
		calls = []

		def fake_get(path, params, token=None):
			calls.append(params["fields"])
			if params["fields"] == ai.AD_FIELDS:
				raise MetaAPIError("(#100) Tried accessing nonexisting field (learning_stage_info)", code=100, http_status=400)
			return {"data": [{"id": 7}]}

		mc = mock.Mock(graph_get=fake_get)
		with mock.patch.object(ai, "_mc", return_value=mc), mock.patch.object(ai, "_log_structure_refused") as logged, mock.patch.object(ai, "structure_fields_on", return_value=True):
			out = ai.fetch_ads("act_1", "tok")
		self.assertEqual([r["id"] for r in out], [7])
		self.assertEqual(calls, [ai.AD_FIELDS, ai.BASE_AD_FIELDS])
		logged.assert_called_once()

	def test_fetch_ads_never_falls_back_on_a_rate_limit(self):
		mc = mock.Mock(graph_get=mock.Mock(side_effect=MetaAPIError("Application request limit reached", code=4, http_status=400)))
		with mock.patch.object(ai, "_mc", return_value=mc), mock.patch.object(ai, "_log_structure_refused") as logged, mock.patch.object(ai, "structure_fields_on", return_value=True):
			with self.assertRaises(Exception):
				ai.fetch_ads("act_1", "tok")
		logged.assert_not_called()
		self.assertTrue(all(c.args[1]["fields"] == ai.AD_FIELDS for c in mc.graph_get.call_args_list))

	def test_without_the_site_switch_the_sync_asks_meta_for_exactly_what_it_always_did(self):
		calls = []

		def fake_get(path, params, token=None):
			calls.append(params["fields"])
			return {"data": [{"id": 1}]}

		with mock.patch.object(ai, "_mc", return_value=mock.Mock(graph_get=fake_get)), mock.patch.object(ai, "structure_fields_on", return_value=False):
			ai.fetch_ads("act_1", "tok")
		self.assertEqual(calls, [ai.BASE_AD_FIELDS])

	def test_the_switch_reads_the_site_config(self):
		for value, want in ((None, False), (0, False), ("0", False), (1, True), ("1", True), ("yes", False)):
			with mock.patch.object(ai.frappe, "conf", {ai.STRUCTURE_CONFIG_KEY: value} if value is not None else {}, create=True):
				self.assertEqual(ai.structure_fields_on(), want, value)

	def test_the_base_fields_are_what_the_sync_read_before(self):
		self.assertEqual(
			ai.BASE_AD_FIELDS,
			"id,name,status,effective_status,created_time,campaign{id,name,objective},adset{id,name},"
			"creative{id,object_type,video_id,thumbnail_url,effective_instagram_media_id,"
			"effective_object_story_id,instagram_permalink_url}",
		)

	def test_rate_limit_stops_cleanly_with_resume_point(self):
		mc = mock.Mock(graph_get=mock.Mock(side_effect=MetaAPIError("Application request limit reached", code=4, http_status=400)))
		with mock.patch.object(ai, "_mc", return_value=mc):
			with self.assertRaises(ai.AdsRateLimited) as cm:
				ai.fetch_insights("act_1", "2026-10-01", "2026-10-07", "tok")
		self.assertEqual(cm.exception.resume_since, "2026-10-01")

	def test_too_much_data_switches_to_async_report_run(self):
		def fake_get(path, params, token=None):
			if path == "act_1/insights":
				raise MetaAPIError("Please reduce the amount of data you're asking for", code=1, http_status=500)
			if path == "R1":
				return {"async_status": "Job Completed", "async_percent_completion": 100}
			if path == "R1/insights":
				return {"data": [INSIGHT_ROW]}
			raise AssertionError(path)

		mc = mock.Mock(graph_get=fake_get, graph_post=mock.Mock(return_value={"report_run_id": "R1"}))
		with mock.patch.object(ai, "_mc", return_value=mc), mock.patch.object(ai.time, "sleep"):
			rows = ai.fetch_insights("act_1", "2026-10-01", "2026-10-07", "tok")
		self.assertEqual(len(rows), 1)
		path, data = mc.graph_post.call_args[0][:2]
		self.assertEqual(path, "act_1/insights")
		self.assertEqual(json.loads(data["time_range"]), {"since": "2026-10-01", "until": "2026-10-07"})
		self.assertEqual(mc.graph_post.call_args[1]["token"], "tok")

	def test_failed_async_job_raises(self):
		def fake_get(path, params, token=None):
			if path == "act_1/insights":
				raise MetaAPIError("too big", code=1)
			return {"async_status": "Job Failed"}

		mc = mock.Mock(graph_get=fake_get, graph_post=mock.Mock(return_value={"report_run_id": "R1"}))
		with mock.patch.object(ai, "_mc", return_value=mc), mock.patch.object(ai.time, "sleep"):
			with self.assertRaises(RuntimeError):
				ai.fetch_insights("act_1", "2026-10-01", "2026-10-07", "tok")

	def test_other_errors_propagate(self):
		mc = mock.Mock(graph_get=mock.Mock(side_effect=MetaAPIError("Invalid token", code=190, http_status=400)))
		with mock.patch.object(ai, "_mc", return_value=mc):
			with self.assertRaises(MetaAPIError):
				ai.fetch_insights("act_1", "2026-10-01", "2026-10-07", "tok")

	def test_date_chunks(self):
		self.assertEqual(
			ai.date_chunks("2026-10-01", "2026-10-15", 7),
			[("2026-10-01", "2026-10-07"), ("2026-10-08", "2026-10-14"), ("2026-10-15", "2026-10-15")],
		)

	def test_service_only_reads(self):
		with open(ai.__file__, encoding="utf-8") as fh:
			src = fh.read()
		self.assertEqual(src.count("graph_post("), 1)  # only the async insights report run
		self.assertNotIn("graph_delete", src)


if __name__ == "__main__":
	unittest.main()
