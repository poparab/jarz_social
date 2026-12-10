"""paid.results (API_CONTRACT 3.12, contract 1.9): what ran in paid and what it did, read from the Meta sync
(Social Ad, Social Ad Daily), per campaign, read-only. Wednesday 25 November 2026."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.api.studio import paid as api
from jarz_social.services.studio import paid_results as svc
from jarz_social.tests.studio._content_world import media_row
from jarz_social.tests.studio._paid_world import PaidCase
from jarz_social.tests.studio._querycount import QueryCounter
from jarz_social.tests.studio.contract import assert_matches_shape, load_fixture

WIN, TEST, TWO, OLD = "WIN – scale", "TEST – creative rounds", "Test Round Two", "25.03"


class TestFixture(unittest.TestCase):
	def test_the_vendored_fixture_matches_its_shape(self):
		assert_matches_shape(load_fixture("paid.results"), "paid.results")


class TestPureRules(unittest.TestCase):
	def test_campaign_kinds(self):
		self.assertEqual(svc.campaign_kind("WIN – scale"), "winners")
		for n in ("TEST – creative rounds", "Test Round Two", "test round 3"):
			self.assertEqual(svc.campaign_kind(n), "test", n)
		for n in ("25.03", "Old-Variations-videos", "", None):
			self.assertEqual(svc.campaign_kind(n), "other", n)

	def test_outcome_and_line(self):
		self.assertEqual(svc.outcome_of(True, False, 0), "scaled")
		self.assertEqual(svc.outcome_of(False, False, 9), "stopped")
		self.assertEqual(svc.outcome_of(False, True, 0), "no_purchases")
		self.assertEqual(svc.outcome_of(False, True, 3), "running")
		self.assertEqual((svc.line_of(150, 150), svc.line_of(151, 150), svc.line_of(None, 150), svc.line_of(90, None)), ("within", "above", None, None))

	def test_running_statuses(self):
		self.assertTrue(svc.is_running("ACTIVE"))
		for s in ("ADSET_PAUSED", "CAMPAIGN_PAUSED", "PAUSED", "", None):
			self.assertFalse(svc.is_running(s), s)

	def test_figures_round_and_guard_zero(self):
		self.assertEqual(svc.figures(1010.4, 6, 1800), {"spend": 1010, "purchases": 6, "purchase_value": 1800, "cpa": 168, "roas": 1.78})
		self.assertEqual(svc.figures(0, 0, 0), {"spend": 0, "purchases": 0, "purchase_value": 0, "cpa": None, "roas": None})


class ResultsCase(PaidCase):
	def setUp(self):
		super().setUp()
		p = mock.patch("jarz_social.services.studio.paid_results.today_cairo", lambda: date(2026, 11, 25))
		p.start()
		self.addCleanup(p.stop)
		def sad(name, campaign, **kw):
			row = {"ad_id": name, "ad_name": f"ad-{name}", "campaign_name": campaign, "effective_status": "ACTIVE", "campaign_status": "ACTIVE",
				"thumbnail_url": f"https://meta.example/{name}.jpg", "creative_type": "video", "spend": 0, "purchases": 0, "purchase_value": 0}  # fmt: skip
			row.update(kw)
			return self.site.add("Social Ad", name=name, **row)

		self.sad = sad
		s = self.site
		# the same creative in test and in WIN: scaled; the WIN copy is itself scaled
		self.sad("W1", WIN, ad_name="t08-v4", first_spend_date=date(2026, 11, 14), last_spend_date=date(2026, 11, 24))
		self.sad("T1", TEST, ad_name="T08-V4", effective_status="ADSET_PAUSED", campaign_status="PAUSED", first_spend_date=date(2026, 11, 14), last_spend_date=date(2026, 11, 20))
		self.sad("T2", TEST, ad_name="rv-1", first_spend_date=date(2026, 11, 14), last_spend_date=date(2026, 11, 24))  # running, within the line
		self.sad("T3", TWO, ad_name="rv-2", first_spend_date=date(2026, 11, 20), last_spend_date=date(2026, 11, 24))  # running, no purchases
		self.sad("T4", TWO, ad_name="rv-3", effective_status="PAUSED", first_spend_date=date(2026, 11, 20), last_spend_date=date(2026, 11, 22))  # stopped, above the line
		self.sad("O1", OLD, ad_name="fix", first_spend_date=date(2026, 10, 18), last_spend_date=date(2026, 11, 25), thumbnail_url=None)
		self.sad("OLD", TEST, ad_name="october", effective_status="PAUSED", last_spend_date=date(2026, 10, 30))  # spent before the period only
		self.sad("L1", OLD, ad_name="lifetime-only", last_spend_date=date(2026, 11, 10), spend=700, purchases=7, purchase_value=2100)  # no daily rows
		for sa, day, sp, pu in (
			("W1", date(2026, 11, 14), 1000, 6), ("W1", date(2026, 11, 20), 1000, 5), ("W1", date(2026, 11, 24), 2000, 12),
			("T1", date(2026, 11, 14), 500, 2), ("T1", date(2026, 11, 20), 500, 0),
			("T2", date(2026, 11, 19), 500, 5), ("T2", date(2026, 11, 24), 100, 1),
			("T3", date(2026, 11, 24), 300, 0),
			("T4", date(2026, 11, 22), 600, 3),
			("O1", date(2026, 10, 20), 900, 9), ("O1", date(2026, 11, 25), 400, 2),
			("OLD", date(2026, 10, 30), 800, 4),
		):
			self.daily(sa, day, sp, pu, impressions=1000, plays=250)
		s.tables["Social Ad Daily"][-1]["thruplays"] = 50  # one row carries thruplays, to see hold

	def run_call(self, **kw):
		out = self.call(api.results, **kw)
		assert_matches_shape(out, "paid.results")
		return out

	def camp(self, out, name):
		return next(c for c in out["campaigns"] if c["name"] == name)

	def found(self, out, ad_id):
		return next(a for c in out["campaigns"] for a in c["ads"] if a["id"] == ad_id)


class TestTotalsAndCampaigns(ResultsCase):
	def test_period_totals_come_from_the_daily_rows_not_the_lifetime_columns(self):
		out = self.run_call()
		self.assertEqual((out["since"], out["until"], out["week_start"], out["data_until"]), ("2026-11-01", "2026-11-25", "2026-11-19", "2026-11-25"))
		# W1 4000 + T1 1000 + T2 600 + T3 300 + T4 600 + O1 400 (Nov only, not the 900 in October) + L1 700 (lifetime fallback)
		self.assertEqual(out["totals"]["spend"], 7600)
		self.assertEqual(out["totals"]["purchases"], 23 + 2 + 6 + 0 + 3 + 2 + 7)
		self.assertEqual(out["winner_line"], 150)

	def test_week_totals_are_the_last_seven_days_whatever_since_is(self):
		a = self.run_call()["week"]
		b = self.run_call(since="2026-11-24")["week"]
		self.assertEqual(a, b)
		# 19-25 Nov: W1 3000 (20th, 24th), T1 500 (20th), T2 600 (19th, 24th), T3 300, T4 600, O1 400; the lifetime-only ad has no day to place
		self.assertEqual((a["spend"], a["purchases"]), (5400, 5 + 12 + 0 + 6 + 0 + 3 + 2))

	def test_since_moves_the_period(self):
		out = self.run_call(since="2026-11-22")
		self.assertEqual(out["totals"]["spend"], 2000 + 100 + 300 + 600 + 400)  # the lifetime-only ad last spent on the 10th
		self.assertNotIn("T1", [a["id"] for c in out["campaigns"] for a in c["ads"]])

	def test_campaigns_most_recent_spend_first_with_kind_and_status(self):
		out = self.run_call()
		names = [c["name"] for c in out["campaigns"]]
		self.assertEqual(names, [OLD, WIN, TEST, TWO])  # O1 spent on the 25th, W1 on the 24th, T2 on the 24th (and 3 left), T3 24th, then
		w, t = self.camp(out, WIN), self.camp(out, TEST)
		self.assertEqual((w["kind"], t["kind"], self.camp(out, OLD)["kind"], self.camp(out, TWO)["kind"]), ("winners", "test", "other", "test"))
		self.assertEqual((w["run"], t["run"]), ("running", "running"))  # the TEST campaign has one active ad row and one paused: a mix reads Running
		self.assertEqual(w["figures"], {"spend": 4000, "purchases": 23, "purchase_value": 6900, "cpa": 174, "roas": 1.73})

	def test_an_ad_that_spent_only_before_the_period_is_left_out(self):
		self.assertNotIn("OLD", [a["id"] for c in self.run_call()["campaigns"] for a in c["ads"]])

	def test_the_campaign_filter(self):
		out = self.run_call(campaign=TWO)
		self.assertEqual([c["name"] for c in out["campaigns"]], [TWO])
		self.assertEqual((out["totals"]["spend"], out["week"]["spend"]), (900, 900))

	def test_nothing_in_the_period_is_empty_not_an_error(self):
		out = self.run_call(since="2026-12-30")
		self.assertEqual((out["campaigns"], out["totals"]["spend"]), ([], 0))


class TestAds(ResultsCase):
	def test_ads_sort_by_spend_and_carry_the_period_figures(self):
		t = self.camp(self.run_call(), TEST)
		self.assertEqual([a["id"] for a in t["ads"]], ["T1", "T2"])
		a = self.found(self.run_call(), "T2")
		self.assertEqual(a["figures"], {"spend": 600, "purchases": 6, "purchase_value": 1800, "cpa": 100, "roas": 3.0})
		self.assertEqual((a["first_spend"], a["last_spend"], a["from_lifetime"], a["creative_type"]), ("2026-11-14", "2026-11-24", False, "video"))

	def test_outcomes(self):
		out = self.run_call()
		got = {i: self.found(out, i)["outcome"] for i in ("W1", "T1", "T2", "T3", "T4", "O1")}
		self.assertEqual(got, {"W1": "scaled", "T1": "scaled", "T2": "running", "T3": "no_purchases", "T4": "stopped", "O1": "running"})
		self.assertEqual((self.found(out, "T1")["run"], self.found(out, "T4")["run"], self.found(out, "T2")["run"]), ("stopped", "stopped", "running"))

	def test_the_winner_line_marks_within_and_above(self):
		out = self.run_call()
		self.assertEqual((self.found(out, "T2")["line"], self.found(out, "T4")["line"], self.found(out, "T3")["line"]), ("within", "above", None))  # 100 / 200 / no purchases

	def test_an_ad_without_daily_rows_uses_its_lifetime_numbers_and_says_so(self):
		a = self.found(self.run_call(), "L1")
		self.assertTrue(a["from_lifetime"])
		self.assertEqual(a["figures"], {"spend": 700, "purchases": 7, "purchase_value": 2100, "cpa": 100, "roas": 3.0})
		self.assertFalse(self.found(self.run_call(), "T2")["from_lifetime"])

	def test_hook_and_hold_come_from_the_period_days(self):
		a = self.found(self.run_call(), "T4")
		self.assertEqual(a["hook3"], 25.0)  # 250 plays of 1000 impressions
		self.assertEqual(a["hold"], 0.0)  # no thruplays recorded: 0 of 250

	def test_the_period_does_not_use_the_lifetime_columns_when_daily_rows_exist(self):
		self.site.row("Social Ad", "T2")["spend"] = 99999
		self.assertEqual(self.found(self.run_call(), "T2")["figures"]["spend"], 600)


class TestCreatives(ResultsCase):
	def setUp(self):
		super().setUp()
		s = self.site
		s.add("Studio Media", **media_row(901, "image"))
		s.add("Studio Version Media", parent="PC-90001-v1", parenttype="Studio Version", media="MED-000000901", lang=None, idx=1)
		self.piece_version(1)
		s.add("Social Post", name="SP-1", title="A post", studio_piece="PC-90001", studio_version="PC-90001-v1", ig_media_id="IG-1")
		self.piece_version(2)
		s.add("Studio Media", **media_row(902, "image"))
		s.add("Studio Version Media", parent="PC-90002-v1", parenttype="Studio Version", media="MED-000000902", lang=None, idx=1)
		self.piece_version(3)

	def test_the_social_post_link_gives_the_piece_and_its_picture(self):
		self.site.row("Social Ad", "T2")["social_post"] = "SP-1"
		c = self.found(self.run_call(), "T2")["creative"]
		self.assertEqual((c["matched_by"], c["piece"]["id"], c["piece"]["title"], c["thumb_source"]), ("post", "PC-90001", "Static 1", "studio"))
		self.assertTrue(c["thumb_url"].endswith("/MED-000000901/thumb.jpg"))

	def test_a_planned_ad_links_its_piece_through_the_plan(self):
		self.ad("AD-P", state="Testing", social_ad="T4", piece="PC-90002", version="PC-90002-v1")
		c = self.found(self.run_call(), "T4")["creative"]
		self.assertEqual((c["matched_by"], c["piece"]["id"], c["thumb_source"]), ("plan", "PC-90002", "studio"))

	def test_the_same_instagram_media_finds_the_post(self):
		self.site.row("Social Ad", "T3")["instagram_media_id"] = "IG-1"
		c = self.found(self.run_call(), "T3")["creative"]
		self.assertEqual((c["matched_by"], c["piece"]["id"]), ("media", "PC-90001"))

	def test_no_match_falls_back_to_the_meta_thumbnail_then_to_none(self):
		out = self.run_call()
		self.assertEqual(self.found(out, "T2")["creative"], {"piece": None, "asset": None, "matched_by": "none", "thumb_url": "https://meta.example/T2.jpg", "thumb_source": "meta"})
		self.assertEqual(self.found(out, "O1")["creative"], {"piece": None, "asset": None, "matched_by": "none", "thumb_url": None, "thumb_source": "none"})

	def test_a_piece_without_a_picture_keeps_the_piece_and_uses_the_meta_thumbnail(self):
		self.ad("AD-Q", state="Testing", social_ad="T2", piece="PC-90003")
		c = self.found(self.run_call(), "T2")["creative"]
		self.assertEqual((c["piece"]["id"], c["thumb_source"], c["thumb_url"]), ("PC-90003", "meta", "https://meta.example/T2.jpg"))

	def test_the_same_piece_in_win_makes_a_test_ad_scaled_whatever_its_name(self):
		self.site.row("Social Ad", "T2")["social_post"] = "SP-1"
		self.site.row("Social Ad", "W1")["social_post"] = "SP-1"
		self.assertEqual(self.found(self.run_call(), "T2")["outcome"], "scaled")

	def test_the_piece_stored_on_the_ad_comes_first_and_says_how_it_was_found(self):
		for how, wire in (("Map", "map"), ("Name", "name"), ("Creative", "creative"), ("Post", "post"), ("Studio Ad", "plan")):
			self.site.row("Social Ad", "T2").update(studio_piece="PC-90002", piece_match=how, social_post="SP-1")  # the post says PC-90001
			c = self.found(self.run_call(), "T2")["creative"]
			self.assertEqual((c["matched_by"], c["piece"]["id"], c["thumb_source"]), (wire, "PC-90002", "studio"), how)
			self.assertTrue(c["thumb_url"].endswith("/MED-000000902/thumb.jpg"))

	def test_a_stored_piece_uses_the_plan_version_when_the_plan_is_the_same_piece(self):
		self.site.add("Studio Version", name="PC-90002-v2", piece="PC-90002", version_no=2, kind="static", is_current=0, hidden=0, creation=datetime(2026, 11, 23), modified=datetime(2026, 11, 24))
		self.site.add("Studio Media", **media_row(903, "image"))
		self.site.add("Studio Version Media", parent="PC-90002-v2", parenttype="Studio Version", media="MED-000000903", lang=None, idx=1)
		self.ad("AD-V", state="Testing", social_ad="T4", piece="PC-90002", version="PC-90002-v2")
		self.site.row("Social Ad", "T4").update(studio_piece="PC-90002", piece_match="Map")
		c = self.found(self.run_call(), "T4")["creative"]
		self.assertEqual((c["matched_by"], c["piece"]["id"]), ("map", "PC-90002"))
		self.assertTrue(c["thumb_url"].endswith("/MED-000000903/thumb.jpg"))

	def test_a_stored_piece_makes_a_test_ad_scaled_when_the_same_piece_runs_in_win(self):
		self.site.row("Social Ad", "T2").update(studio_piece="PC-90001", piece_match="Name")
		self.site.row("Social Ad", "W1").update(studio_piece="PC-90001", piece_match="Map")
		self.assertEqual(self.found(self.run_call(), "T2")["outcome"], "scaled")

	def test_an_ad_with_no_stored_piece_still_uses_the_older_routes(self):
		self.site.row("Social Ad", "T2")["social_post"] = "SP-1"
		self.assertEqual(self.found(self.run_call(), "T2")["creative"]["matched_by"], "post")

	def asset(self, n=1, media=True):
		if media:
			self.site.add("Studio Media", **media_row(950 + n, "image"))
		self.site.add("Studio Asset", name=f"AST-{n}", title=f"Old reel {n}", kind="Old creative", media=f"MED-{950 + n:09d}" if media else None)
		return f"AST-{n}"

	def test_an_ad_with_only_a_library_file_shows_the_file_and_its_picture(self):
		self.site.row("Social Ad", "T3")["studio_asset"] = self.asset(1)
		c = self.found(self.run_call(), "T3")["creative"]
		self.assertEqual((c["piece"], c["matched_by"], c["thumb_source"]), (None, "asset", "asset"))
		self.assertEqual({k: c["asset"][k] for k in ("id", "title", "kind")}, {"id": "AST-1", "title": "Old reel 1", "kind": "Old creative"})
		self.assertTrue(c["thumb_url"].endswith("/MED-000000951/thumb.jpg") and c["asset"]["thumb_url"] == c["thumb_url"])

	def test_a_file_without_a_picture_keeps_the_file_and_uses_the_meta_thumbnail(self):
		self.site.row("Social Ad", "T3")["studio_asset"] = self.asset(2, media=False)
		c = self.found(self.run_call(), "T3")["creative"]
		self.assertEqual((c["matched_by"], c["asset"]["id"], c["asset"]["thumb_url"], c["thumb_source"], c["thumb_url"]), ("asset", "AST-2", None, "meta", "https://meta.example/T3.jpg"))

	def test_a_piece_beats_the_file(self):
		self.site.row("Social Ad", "T2").update(studio_asset=self.asset(3), studio_piece="PC-90001", piece_match="Map")
		c = self.found(self.run_call(), "T2")["creative"]
		self.assertEqual((c["matched_by"], c["piece"]["id"], c["asset"], c["thumb_source"]), ("map", "PC-90001", None, "studio"))

	def test_the_same_file_in_win_makes_a_test_ad_scaled_whatever_its_name(self):
		a = self.asset(4)
		self.site.row("Social Ad", "T2")["studio_asset"] = a
		self.site.row("Social Ad", "W1")["studio_asset"] = a
		self.assertEqual(self.found(self.run_call(), "T2")["outcome"], "scaled")

	def test_an_ad_with_nothing_has_no_asset(self):
		self.assertIsNone(self.found(self.run_call(), "T3")["creative"]["asset"])


class TestAccessAndCost(ResultsCase):
	def test_founder_and_lead_may_read_and_others_are_refused(self):
		for who in ("abdelrahman", "ali"):
			self.login(who)
			self.assertIsNotNone(self.call(api.results))
		self.login("kareem")
		self.refused("NOT_PERMITTED", api.results)

	def test_the_endpoint_is_a_read(self):
		self.assertEqual(set(api.results.studio_roles) & {"Studio Founder", "Studio Marketing Lead"}, {"Studio Founder", "Studio Marketing Lead"})

	def test_the_read_count_does_not_grow_with_the_number_of_ads(self):
		def count():
			with QueryCounter() as q:
				self.call(api.results)
			return q.n

		self.site.add("Studio Media", **media_row(990, "image"))
		self.site.add("Studio Asset", name="AST-9", title="Old", kind="Old creative", media="MED-000000990")
		self.site.row("Social Ad", "T3")["studio_asset"] = "AST-9"
		small = count()
		for i in range(40):
			n = f"X{i}"
			self.sad(n, TEST if i % 2 else WIN, ad_name=f"x{i}", last_spend_date=date(2026, 11, 24), instagram_media_id=f"IGX{i}", social_post=None, studio_piece="PC-90001" if i % 3 else None, piece_match="Map" if i % 3 else None, studio_asset="AST-9" if i % 3 == 0 else None)
			self.daily(n, date(2026, 11, 23), 50 + i, i % 3)
		self.assertLessEqual(count(), small + 1)
		self.assertLessEqual(small, 16)


if __name__ == "__main__":
	unittest.main()
