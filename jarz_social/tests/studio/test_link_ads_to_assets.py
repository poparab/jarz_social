"""patch link_ads_to_assets: the reviewed ad-to-file map is applied once, never over a set link."""

from __future__ import annotations

import unittest

from jarz_social.patches import link_ads_to_assets as patch
from jarz_social.tests.studio._stub import FakeSite


def entry(asset, confidence="exact"):
	return {"asset": asset, "ad_name": "x", "evidence": "e", "confidence": confidence}


class TestApplyMap(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		for n in ("AST-1", "AST-2"):
			self.site.add("Studio Asset", name=n, title=n)
		self.site.add("Social Ad", name="100", ad_id="100", ad_name="a")
		self.site.add("Social Ad", name="200", ad_id="200", ad_name="b", studio_asset="AST-2")
		self.site.add("Social Ad", name="300", ad_id="300", ad_name="c", studio_piece="PC-1", piece_match="Map")

	def asset(self, name):
		return self.site.row("Social Ad", name).get("studio_asset")

	def test_it_sets_the_file_and_a_second_run_changes_nothing(self):
		entries = {"100": entry("AST-1", "strong")}
		self.assertEqual(patch.apply_map(entries), {"set": 1, "kept": 0, "no_ad": 0, "no_asset": 0, "skipped": 0})
		self.assertEqual(self.asset("100"), "AST-1")
		self.assertEqual(patch.apply_map(entries)["kept"], 1)

	def test_a_set_file_and_an_ad_with_a_piece_are_never_changed(self):
		out = patch.apply_map({"200": entry("AST-1"), "300": entry("AST-1")})
		self.assertEqual((out["kept"], out["set"]), (2, 0))
		self.assertEqual((self.asset("200"), self.asset("300")), ("AST-2", None))

	def test_unknown_ad_or_file_and_weak_entries_are_skipped(self):
		out = patch.apply_map({"999": entry("AST-1"), "100": entry("AST-99"), "300": entry("AST-1", "weak")})
		self.assertEqual((out["no_ad"], out["no_asset"], out["skipped"], out["set"]), (1, 1, 1, 0))


class TestTheShippedMap(unittest.TestCase):
	def test_every_entry_has_a_file_evidence_and_a_trusted_confidence_and_no_piece_ad_is_in_it(self):
		from jarz_social.patches import link_ads_to_pieces as pieces

		data, mapped = patch.load_map(), pieces.load_map()
		self.assertGreaterEqual(len(data), 25)
		for ad_id, e in data.items():
			self.assertRegex(e["asset"], r"^AST-\d{7}$")
			self.assertIn(e["confidence"], patch.TRUSTED)
			self.assertTrue(e["evidence"].strip(), ad_id)
			self.assertNotIn(ad_id, mapped, "an ad with a piece takes no file")


if __name__ == "__main__":
	unittest.main()
