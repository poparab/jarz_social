"""ads_match: link each Studio Ad to the synced Meta ad, never guessing."""

from __future__ import annotations

import json
import unittest
from datetime import date

from jarz_social.services.studio import stored_lines, words
from jarz_social.services.studio.jobs import ads_match as am
from jarz_social.tests.studio.jobs._world import NOW, World


def studio(name, ad_name="", meta_ad_id="", social_ad=None, archived=0):
	return {"name": name, "ad_name": ad_name, "meta_ad_id": meta_ad_id, "social_ad": social_ad, "archived": archived}


def social(ad_id, ad_name):
	return {"name": ad_id, "ad_id": ad_id, "ad_name": ad_name}


class TestDecide(unittest.TestCase):
	def test_by_meta_id_and_by_name(self):
		out = am.decide(
			[studio("AD-1", "E08", meta_ad_id="900"), studio("AD-2", "  mango   reel ")],
			[social("900", "other"), social("901", "Mango Reel")],
		)
		self.assertEqual([(x["ad"], x["social_ad"], x["how"]) for x in out["link"]], [("AD-1", "900", "meta_ad_id"), ("AD-2", "901", "name")])
		self.assertEqual(out["ambiguous"], [])

	def test_a_name_on_several_synced_ads_is_never_guessed(self):
		out = am.decide([studio("AD-1", "E08")], [social("1", "E08"), social("2", "E08")])
		self.assertEqual(out["link"], [])
		self.assertEqual(out["ambiguous"], [{"ad": "AD-1", "ad_name": "E08", "n": 2}])

	def test_two_studio_ads_with_one_name_are_ambiguous(self):
		out = am.decide([studio("AD-1", "E08"), studio("AD-2", "e08")], [social("1", "E08")])
		self.assertEqual(out["link"], [])
		self.assertEqual(len(out["ambiguous"]), 2)

	def test_a_link_is_kept_a_taken_synced_ad_is_not_reused_and_archived_ads_are_left(self):
		out = am.decide(
			[studio("AD-1", "E08", social_ad="1"), studio("AD-2", "E08"), studio("AD-3", "X", archived=1)],
			[social("1", "E08"), social("3", "X")],
		)
		self.assertEqual(out, {"link": [], "ambiguous": []})

	def test_a_meta_id_not_synced_yet_waits_and_a_blank_name_never_matches(self):
		out = am.decide([studio("AD-1", "E08", meta_ad_id="404"), studio("AD-2", "")], [social("1", "E08"), social("2", "")])
		self.assertEqual(out, {"link": [], "ambiguous": []})

	def test_one_synced_ad_goes_to_one_studio_ad(self):
		out = am.decide([studio("AD-1", meta_ad_id="900"), studio("AD-2", meta_ad_id="900")], [social("900", "x")])
		self.assertEqual([x["ad"] for x in out["link"]], ["AD-1"])


TODAY = date(2026, 11, 25)


def meta(ad_id, ad_name="x", status="ACTIVE", created="2026-11-23 10:00:00"):
	return {"name": ad_id, "ad_id": ad_id, "ad_name": ad_name, "effective_status": status, "created_time": created}


class TestUnplanned(unittest.TestCase):
	def found(self, studio_ads, social_ads, window=7):
		return [u["ad"] for u in am.unplanned(studio_ads, social_ads, TODAY, window)]

	def test_an_active_young_ad_with_no_plan_is_listed(self):
		self.assertEqual(self.found([], [meta("1"), meta("2")]), ["1", "2"])

	def test_a_plan_by_link_by_meta_id_or_by_name_covers_it(self):
		plans = [studio("P1", "other", social_ad="1"), studio("P2", "other2", meta_ad_id="2"), studio("P3", "  Mango   REEL ")]
		ads = [meta("1"), meta("2"), meta("3", "mango reel"), meta("4", "no plan")]
		self.assertEqual(self.found(plans, ads), ["4"])

	def test_an_archived_plan_is_still_a_plan(self):
		self.assertEqual(self.found([studio("P1", "x", social_ad="1", archived=1)], [meta("1")]), [])

	def test_only_active_ads_count(self):
		ads = [meta("1", status="PAUSED"), meta("2", status="CAMPAIGN_PAUSED"), meta("3", status="ADSET_PAUSED"), meta("4", status="ACTIVE")]
		self.assertEqual(self.found([], ads), ["4"])

	def test_the_window_is_drift_days_back_from_the_creation_day(self):
		ads = [meta("1", created="2026-11-18 00:00:00"), meta("2", created="2026-11-17 23:59:00"), meta("3", created=None), meta("4", created="2026-11-25 09:00:00")]
		self.assertEqual(self.found([], ads, 7), ["1", "4"])  # 7 days back: from 18 Nov
		self.assertEqual(self.found([], ads, 8), ["2", "1", "4"])
		self.assertEqual(self.found([], ads, 1), ["4"])

	def test_a_blank_name_does_not_match_a_plan_with_a_blank_name(self):
		self.assertEqual(self.found([studio("P1", "")], [meta("1", "")]), ["1"])

	def test_the_line_reads_in_both_languages_with_the_day(self):
		rows = am.unplanned_rows(am.unplanned([], [meta("9", "Mango reel")], TODAY, 7))
		self.assertEqual((rows[0]["key"], rows[0]["section"], rows[0]["level"], rows[0]["owner"]), ("unplanned:9", "paid", "warn", "Abdelrahman"))
		self.assertEqual(
			str(rows[0]["text"]),
			"The Meta ad Mango reel (created 23 Nov) is running but is in no plan. Add it to a round, or set its Meta ad id on its plan ad.",
		)
		self.assertIn("اتعمل 23 نوفمبر", words.render(rows[0]["text"], "ar"))


def sad(name, ad_name="x", studio_piece=None, **kw):
	row = {"name": name, "ad_name": ad_name, "studio_piece": studio_piece, "creative_id": "", "instagram_media_id": "", "fb_post_id": "", "social_post": None}
	row.update(kw)
	return row


def pieces(*pairs):
	return [{"name": n, "legacy_id": lid} for n, lid in pairs]


PIECES = pieces(("PC-00003", "cx-3"), ("PC-00232", "cx-372"), ("PC-00300", "cx-3721"), ("PC-00500", None))


class TestNameToken(unittest.TestCase):
	def test_whole_token_only(self):
		self.assertEqual(am.name_token("cx-372-delivery"), "cx-372")
		self.assertEqual(am.name_token("  CX-372"), "cx-372")
		self.assertEqual(am.name_token("PC-00232 v2"), "pc-00232")
		self.assertEqual(am.name_token("cx-3721-x"), "cx-3721")
		for bad in ("cx-372a", "xcx-372", "st-007-pick-one", "cx-", "", None, "Fixable image"):
			self.assertIsNone(am.name_token(bad), bad)


class TestDecidePieces(unittest.TestCase):
	def run_it(self, ads, plans=(), posts=(), pcs=PIECES, vmap=None):
		return {r["ad"]: (r["piece"], r["how"]) for r in am.decide_pieces(ads, plans, pcs, posts, vmap)}

	def test_name_route_keeps_cx_3_apart_from_cx_372(self):
		out = self.run_it([sad("1", "cx-372-delivery"), sad("2", "cx-3-menu"), sad("3", "cx-3721"), sad("4", "cx-37")])
		self.assertEqual(out, {"1": ("PC-00232", "Name"), "2": ("PC-00003", "Name"), "3": ("PC-00300", "Name")})

	def test_name_route_by_piece_name_and_ignores_unknown_pieces(self):
		out = self.run_it([sad("1", "pc-00232-v2"), sad("2", "PC-99999"), sad("3", "cx-999")])
		self.assertEqual(out, {"1": ("PC-00232", "Name")})

	def test_a_legacy_id_held_by_two_pieces_is_not_guessed(self):
		out = self.run_it([sad("1", "cx-5")], pcs=pieces(("PC-1", "cx-5"), ("PC-2", "CX-5")))
		self.assertEqual(out, {})

	def test_studio_ad_route_by_piece_or_by_version_and_it_beats_the_name(self):
		plans = [
			{"social_ad": "1", "piece": "PC-00500", "version": None, "archived": 0},
			{"social_ad": "2", "piece": None, "version": "PC-00232-v1", "archived": 0},
			{"social_ad": "3", "piece": "PC-00500", "version": None, "archived": 1},
		]
		out = self.run_it([sad("1", "cx-372-x"), sad("2", "none"), sad("3", "none")], plans, vmap={"PC-00232-v1": "PC-00232"})
		self.assertEqual(out, {"1": ("PC-00500", "Studio Ad"), "2": ("PC-00232", "Studio Ad")})

	def test_creative_route_covers_an_ad_copied_into_another_campaign(self):
		ads = [
			sad("1", "cx-372-x", creative_id="C1", instagram_media_id="IG1"),
			sad("2", "copy", creative_id="C1"),
			sad("3", "same media", creative_id="C9", instagram_media_id="IG1"),
			sad("4", "other", creative_id="C4"),
		]
		out = self.run_it(ads)
		self.assertEqual(out, {"1": ("PC-00232", "Name"), "2": ("PC-00232", "Creative"), "3": ("PC-00232", "Creative")})

	def test_creative_route_uses_a_link_that_was_already_set_and_stays_quiet_when_ads_disagree(self):
		ads = [
			sad("1", "a", studio_piece="PC-00232", creative_id="C1"),
			sad("2", "b", studio_piece="PC-00003", creative_id="C2"),
			sad("3", "copy of 1", creative_id="C1"),
			sad("4", "mixed", creative_id="C1", instagram_media_id="IG2"),
			sad("5", "carrier of 2", instagram_media_id="IG2", studio_piece="PC-00003"),
		]
		out = self.run_it(ads)
		self.assertEqual(out["3"], ("PC-00232", "Creative"))
		self.assertNotIn("4", out)  # C1 says PC-00232, IG2 says PC-00003: never a guess

	def test_post_route_by_social_post_instagram_media_and_facebook_story(self):
		posts = [
			{"name": "SP-1", "studio_piece": "PC-00232", "ig_media_id": "IGM", "fb_post_id": None},
			{"name": "SP-2", "studio_piece": "PC-00003", "ig_media_id": None, "fb_post_id": "9_555"},
			{"name": "SP-3", "studio_piece": "PC-GONE", "ig_media_id": "IGX", "fb_post_id": None},
		]
		ads = [sad("1", social_post="SP-1"), sad("2", instagram_media_id="IGM"), sad("3", fb_post_id="106_555"), sad("4", instagram_media_id="IGX")]
		out = self.run_it(ads, posts=posts)
		self.assertEqual(out, {"1": ("PC-00232", "Post"), "2": ("PC-00232", "Post"), "3": ("PC-00003", "Post")})

	def test_a_set_link_is_never_changed_and_nothing_found_stays_empty(self):
		out = self.run_it([sad("1", "cx-372", studio_piece="PC-00500"), sad("2", "no code")])
		self.assertEqual(out, {})


class TestRunPieces(World):
	def seed(self):
		self.site.add("Studio Piece", name="PC-00232", title="At your door", legacy_id="cx-372", archived=0)
		self.site.add("Studio Piece", name="PC-00003", title="Menu", legacy_id="cx-3", archived=0)
		self.site.add("Social Ad", name="10", ad_id="10", ad_name="cx-372-delivery", creative_id="C1")
		self.site.add("Social Ad", name="11", ad_id="11", ad_name="copy in WIN", creative_id="C1")
		self.site.add("Social Ad", name="12", ad_id="12", ad_name="cx-3-menu")
		self.site.add("Social Ad", name="13", ad_id="13", ad_name="kept", studio_piece="PC-00003", piece_match="Map")

	def test_it_stores_the_piece_and_how_and_a_second_run_does_nothing(self):
		self.seed()
		out = am.run(NOW)
		self.assertEqual((out["status"], out["counts"]["piece_linked"], out["counts"]["piece_name"], out["counts"]["piece_creative"]), ("ok", 3, 2, 1))
		rows = {n: (self.site.row("Social Ad", n).get("studio_piece"), self.site.row("Social Ad", n).get("piece_match")) for n in "10 11 12 13".split()}
		self.assertEqual(rows, {"10": ("PC-00232", "Name"), "11": ("PC-00232", "Creative"), "12": ("PC-00003", "Name"), "13": ("PC-00003", "Map")})
		self.assertEqual(am.run(NOW)["counts"].get("piece_linked", 0), 0)

	def test_a_plan_ad_with_only_a_version_links_its_synced_ad(self):
		self.site.add("Studio Piece", name="PC-00019", title="Every spoon", legacy_id="cx-58", archived=0)
		self.site.add("Studio Version", name="PC-00019-v1", piece="PC-00019")
		self.site.add("Social Ad", name="20", ad_id="20", ad_name="Y06-v4")
		self.site.add("Studio Ad", name="AD-1", ad_name="reel-y06-v4", meta_ad_id="20", social_ad="20", piece=None, version="PC-00019-v1", archived=0)
		am.run(NOW)
		row = self.site.row("Social Ad", "20")
		self.assertEqual((row["studio_piece"], row["piece_match"]), ("PC-00019", "Studio Ad"))


class TestDecideAssets(unittest.TestCase):
	ASSETS = [{"name": "AST-1", "legacy_id": "reel-e01-v3"}, {"name": "AST-2", "legacy_id": "reel-x16-v3"}, {"name": "AST-3", "legacy_id": "dup"}, {"name": "AST-4", "legacy_id": "DUP"}]

	def run_it(self, ads, plans=()):
		return {r["ad"]: (r["asset"], r["how"]) for r in am.decide_assets(ads, plans, self.ASSETS)}

	def test_the_plan_ads_legacy_media_id_names_the_file(self):
		plans = [
			{"social_ad": "1", "legacy_media_id": "REEL-E01-v3", "archived": 0},
			{"social_ad": "2", "legacy_media_id": "dup", "archived": 0},
			{"social_ad": "3", "legacy_media_id": "reel-x16-v3", "archived": 1},
			{"social_ad": "4", "legacy_media_id": "nothing-like-it", "archived": 0},
		]
		out = self.run_it([sad("1"), sad("2"), sad("3"), sad("4")], plans)
		self.assertEqual(out, {"1": ("AST-1", "Studio Ad")})  # two files behind one id, an archived plan and an unknown id: no guess

	def test_a_name_alone_never_finds_a_file(self):
		self.assertEqual(self.run_it([sad("1", "E01_the_spoon"), sad("2", "reel-e01-v3")]), {})

	def test_the_same_creative_as_a_file_linked_ad_and_only_when_they_agree(self):
		ads = [
			sad("1", studio_asset="AST-1", creative_id="C1"),
			sad("2", creative_id="C1"),
			sad("3", instagram_media_id="IG9"),
			sad("4", studio_asset="AST-2", instagram_media_id="IG9"),
			sad("5", creative_id="C1", instagram_media_id="IG9"),
		]
		ads[0]["studio_asset"] = "AST-1"
		out = self.run_it(ads)
		self.assertEqual(out["2"], ("AST-1", "Creative"))
		self.assertEqual(out["3"], ("AST-2", "Creative"))
		self.assertNotIn("5", out)  # C1 says AST-1, IG9 says AST-2

	def test_an_ad_with_a_piece_or_a_file_is_left_alone_and_a_piece_ad_is_no_source(self):
		ads = [sad("1", studio_piece="PC-1", creative_id="C1"), sad("2", creative_id="C1"), sad("3", studio_asset="AST-2", creative_id="C3")]
		self.assertEqual(self.run_it(ads, [{"social_ad": "3", "legacy_media_id": "reel-e01-v3", "archived": 0}]), {})


class TestRunAssets(World):
	def test_a_piece_comes_first_the_file_is_the_fallback_and_a_second_run_does_nothing(self):
		self.site.add("Studio Piece", name="PC-00232", title="At your door", legacy_id="cx-372", archived=0)
		self.site.add("Studio Asset", name="AST-1", legacy_id="reel-e01-v3", title="E01", kind="Old creative")
		self.site.add("Social Ad", name="10", ad_id="10", ad_name="cx-372-delivery", creative_id="C1")
		self.site.add("Social Ad", name="11", ad_id="11", ad_name="E01_the_spoon", creative_id="C2")
		self.site.add("Social Ad", name="12", ad_id="12", ad_name="E01 copy", creative_id="C2")
		self.site.add("Studio Ad", name="AD-1", ad_name="reel-e01-v3", meta_ad_id="11", social_ad="11", legacy_media_id="reel-e01-v3", archived=0)
		out = am.run(NOW)
		self.assertEqual((out["counts"]["piece_linked"], out["counts"]["asset_linked"], out["counts"]["asset_studio_ad"], out["counts"]["asset_creative"]), (1, 2, 1, 1))
		row = lambda n: (self.site.row("Social Ad", n).get("studio_piece"), self.site.row("Social Ad", n).get("studio_asset"))  # noqa: E731
		self.assertEqual((row("10"), row("11"), row("12")), (("PC-00232", None), (None, "AST-1"), (None, "AST-1")))
		self.assertEqual(am.run(NOW)["counts"].get("asset_linked", 0), 0)

	def test_a_piece_ad_never_gets_a_file(self):
		self.site.add("Studio Asset", name="AST-1", legacy_id="reel-e01-v3", title="E01", kind="Old creative")
		self.site.add("Social Ad", name="11", ad_id="11", ad_name="x", studio_piece="PC-1", piece_match="Map")
		self.site.add("Studio Ad", name="AD-1", ad_name="reel-e01-v3", meta_ad_id="11", social_ad="11", legacy_media_id="reel-e01-v3", archived=0)
		am.run(NOW)
		self.assertIsNone(self.site.row("Social Ad", "11").get("studio_asset"))


class TestRun(World):
	def test_it_links_and_fills_the_meta_id_and_a_second_run_does_nothing(self):
		self.site.add("Studio Ad", name="AD-1", ad_name="Mango Reel", meta_ad_id="", social_ad=None, archived=0)
		self.site.add("Social Ad", name="901", ad_id="901", ad_name="mango reel")
		out = am.run(NOW)
		self.assertEqual((out["status"], out["counts"]["linked"], out["counts"]["by_name"]), ("ok", 1, 1))
		row = self.site.row("Studio Ad", "AD-1")
		self.assertEqual((row["social_ad"], row["meta_ad_id"]), ("901", "901"))
		self.assertEqual(am.run(NOW)["counts"].get("linked", 0), 0)

	def test_an_ambiguous_ad_gets_a_warning_that_clears_when_fixed(self):
		self.site.add("Studio Ad", name="AD-1", ad_name="E08", meta_ad_id="", social_ad=None, archived=0)
		self.site.add("Social Ad", name="1", ad_id="1", ad_name="E08")
		self.site.add("Social Ad", name="2", ad_id="2", ad_name="E08")
		am.run(NOW)
		rows = self.signals("jobs-ads-match", resolved=False)
		self.assertEqual((len(rows), rows[0]["section"], rows[0]["owner_name"]), (1, "paid", "Abdelrahman"))
		self.site.set_value("Studio Ad", "AD-1", "meta_ad_id", "2")
		am.run(NOW)
		self.assertEqual(self.signals("jobs-ads-match", resolved=False), [])
		self.assertEqual(self.site.row("Studio Ad", "AD-1")["social_ad"], "2")

	def seed_unplanned(self):
		self.site.add("Social Ad", name="777", ad_id="777", ad_name="Lonely reel", effective_status="ACTIVE", created_time="2026-11-24 09:00:00")

	def test_an_ad_in_no_plan_gets_a_line_for_the_founder_and_the_lead_in_both_languages_that_clears_itself(self):
		self.seed_unplanned()
		out = am.run(NOW)
		self.assertEqual(out["counts"]["unplanned"], 1)
		rows = self.signals("jobs-ads-match", resolved=False)
		self.assertEqual([(r["signal_key"], r["section"], r["level"], r["text_key"]) for r in rows], [("unplanned:777", "paid", "warn", "sig.ads_unplanned")])
		line = stored_lines.unpack(rows[0]["text_key"], rows[0]["text_params_json"], rows[0]["text"])
		self.assertIn("Lonely reel", words.plain(line))
		self.assertIn("Lonely reel", words.render(line, "ar"))
		self.assertEqual(json.loads(rows[0]["ids_json"])["route"], "/paid")
		# it is planned: the line clears on the next run
		self.site.add("Studio Ad", name="AD-9", ad_name="lonely reel", meta_ad_id="", social_ad=None, archived=0)
		am.run(NOW)
		self.assertEqual(self.signals("jobs-ads-match", resolved=False), [])
		self.assertEqual(self.site.row("Studio Ad", "AD-9")["social_ad"], "777")  # the same run linked it by name

	def test_the_line_clears_when_the_ad_is_paused_or_leaves_the_window(self):
		self.seed_unplanned()
		am.run(NOW)
		self.site.set_value("Social Ad", "777", "effective_status", "PAUSED")
		am.run(NOW)
		self.assertEqual(self.signals("jobs-ads-match", resolved=False), [])
		self.site.set_value("Social Ad", "777", "effective_status", "ACTIVE")
		am.run(NOW)
		self.assertEqual(len(self.signals("jobs-ads-match", resolved=False)), 1)
		self.site.set_value("Social Ad", "777", "created_time", "2026-11-01 09:00:00")
		am.run(NOW)
		self.assertEqual(self.signals("jobs-ads-match", resolved=False), [])

	def test_the_window_is_the_drift_days_rule(self):
		self.seed_unplanned()  # created the day before
		self.site.add("Social Ad", name="778", ad_id="778", ad_name="Older", effective_status="ACTIVE", created_time="2026-11-15 09:00:00")
		am.run(NOW)
		self.assertEqual([r["signal_key"] for r in self.signals("jobs-ads-match", resolved=False)], ["unplanned:777"])  # 10 days old: outside 7
		self.site.set_value("Studio Rule", "drift_days", "default_value", 14)
		from jarz_social.services.studio import rules

		rules.clear_cache()
		am.run(NOW)
		self.assertEqual(sorted(r["signal_key"] for r in self.signals("jobs-ads-match", resolved=False)), ["unplanned:777", "unplanned:778"])

	def test_an_earlier_days_open_line_is_closed(self):
		self.site.add("Studio Signal", signal_date=date(2026, 11, 24), section="paid", src="jobs-ads-match", signal_key="unplanned:5", level="warn", text="old", resolved=0)
		am.run(NOW)
		self.assertEqual(self.signals("jobs-ads-match", resolved=False), [])

	def test_it_does_not_run_in_shadow(self):
		self.shadow()
		self.assertEqual(am.run(NOW)["status"], "shadow")


if __name__ == "__main__":
	unittest.main()
