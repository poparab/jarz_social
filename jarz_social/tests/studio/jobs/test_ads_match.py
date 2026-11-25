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
