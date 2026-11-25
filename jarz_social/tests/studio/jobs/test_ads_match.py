"""ads_match: link each Studio Ad to the synced Meta ad, never guessing."""

from __future__ import annotations

import unittest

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

	def test_it_does_not_run_in_shadow(self):
		self.shadow()
		self.assertEqual(am.run(NOW)["status"], "shadow")


if __name__ == "__main__":
	unittest.main()
