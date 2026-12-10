"""patch link_ads_to_pieces: the reviewed ad-to-piece map is applied once, never over a set link."""

from __future__ import annotations

import json
import unittest

from jarz_social.patches import link_ads_to_pieces as patch
from jarz_social.tests.studio._stub import FakeSite


def entry(piece, confidence="exact", name="x"):
	return {"piece": piece, "ad_name": name, "evidence": "e", "confidence": confidence}


class TestApplyMap(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		for n in ("PC-00001", "PC-00002"):
			self.site.add("Studio Piece", name=n, title=n, archived=0)
		self.site.add("Social Ad", name="100", ad_id="100", ad_name="a")
		self.site.add("Social Ad", name="200", ad_id="200", ad_name="b", studio_piece="PC-00002", piece_match="Name")
		self.site.add("Social Ad", name="300", ad_id="300", ad_name="c")

	def ad(self, name):
		r = self.site.row("Social Ad", name)
		return r.get("studio_piece"), r.get("piece_match")

	def test_it_sets_the_piece_and_marks_it_map_and_a_second_run_changes_nothing(self):
		entries = {"100": entry("PC-00001"), "300": entry("PC-00002", "strong")}
		self.assertEqual(patch.apply_map(entries), {"set": 2, "kept": 0, "no_ad": 0, "no_piece": 0, "skipped": 0})
		self.assertEqual((self.ad("100"), self.ad("300")), (("PC-00001", "Map"), ("PC-00002", "Map")))
		self.assertEqual(patch.apply_map(entries), {"set": 0, "kept": 2, "no_ad": 0, "no_piece": 0, "skipped": 0})

	def test_a_set_link_is_never_overwritten_whatever_its_source(self):
		self.assertEqual(patch.apply_map({"200": entry("PC-00001")})["kept"], 1)
		self.assertEqual(self.ad("200"), ("PC-00002", "Name"))

	def test_an_unknown_ad_or_piece_is_skipped_and_counted(self):
		out = patch.apply_map({"999": entry("PC-00001"), "100": entry("PC-99999")})
		self.assertEqual((out["no_ad"], out["no_piece"], out["set"]), (1, 1, 0))
		self.assertEqual(self.ad("100"), (None, None))

	def test_only_exact_and_strong_entries_with_a_piece_count(self):
		out = patch.apply_map({"100": entry("PC-00001", "weak"), "300": {"piece": None, "ad_name": "Catalog", "evidence": "no piece", "confidence": "none"}})
		self.assertEqual((out["skipped"], out["set"]), (2, 0))


class TestTheShippedMap(unittest.TestCase):
	def test_every_entry_has_a_piece_evidence_and_a_trusted_confidence(self):
		data = patch.load_map()
		self.assertGreaterEqual(len(data), 18)
		for ad_id, e in data.items():
			self.assertTrue(ad_id.isdigit(), ad_id)
			self.assertRegex(e["piece"], r"^PC-\d{5}$")
			self.assertIn(e["confidence"], patch.TRUSTED)
			self.assertTrue(e["evidence"].strip() and e["ad_name"].strip(), ad_id)

	def test_the_file_is_valid_json_and_the_patch_is_listed_after_the_doctype_sync(self):
		with open(patch.MAP_FILE, encoding="utf8") as f:
			json.load(f)
		import os

		with open(os.path.join(os.path.dirname(patch.__file__), "..", "patches.txt"), encoding="utf8") as f:
			txt = f.read()
		self.assertGreater(txt.index("jarz_social.patches.link_ads_to_pieces"), txt.index("[post_model_sync]"))


if __name__ == "__main__":
	unittest.main()
