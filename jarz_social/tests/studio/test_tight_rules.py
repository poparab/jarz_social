"""Tight rules (API_CONTRACT 1.13): finished creatives live in pieces ("Not in a piece"), the Library paid mode, and
the one-time patch that rejects the founder trial reels."""

from __future__ import annotations

import unittest
from datetime import datetime

from jarz_social.api.studio import assets
from jarz_social.patches import reject_founder_trial_pieces as patch
from jarz_social.services.studio import assets as asset_rules
from jarz_social.services.studio import loose_assets
from jarz_social.tests.studio._content_world import ROLES, USERS, World


class TestPure(unittest.TestCase):
	def test_what_is_a_finished_creative(self):
		self.assertTrue(asset_rules.is_finished("Old creative", "raw"))  # the raw tag never excuses it
		self.assertTrue(asset_rules.is_finished("Photo", ""))
		self.assertFalse(asset_rules.is_finished("Photo", "jar\nraw"))
		for kind in ("Clip", "Kitchen shot", "Customer content", "Story photo", "Story frame", "Template"):
			self.assertFalse(asset_rules.is_finished(kind, ""), kind)

	def test_loose_finished_creatives(self):
		rows = [
			{"name": "a", "kind": "Old creative", "tags": "", "status": "New", "media": "M1"},
			{"name": "b", "kind": "Photo", "tags": "", "status": "Used", "media": "M2"},  # held by a version
			{"name": "c", "kind": "Photo", "tags": "raw", "status": "New", "media": "M3"},  # raw material
			{"name": "d", "kind": "Photo", "tags": "", "status": "Retired", "media": "M4"},  # settled
			{"name": "e", "kind": "Old creative", "tags": "", "status": "Skipped", "media": "M5"},
			{"name": "f", "kind": "Clip", "tags": "", "status": "New", "media": "M6"},
		]
		self.assertEqual([r["name"] for r in loose_assets.loose(rows, {"M2"})], ["a"])


class TestLibrary(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		s = self.w.site
		s.login(USERS["ali"], ROLES["ali"])
		for n, (kind, tags, media) in enumerate((("Old creative", "", "MED-000000121"), ("Photo", "", "MED-000000170"), ("Photo", "", "MED-000000177")), 1):
			s.add("Studio Asset", name=f"AST-L{n}", title=f"Loose {n}", kind=kind, tags=tags, media=media, status="New", archived=0, hidden=0,
				rating_open=1, creation=datetime(2026, 11, 20 + n))  # fmt: skip
		# MED-177 is held by PC-00163-v2 (a version file): AST-L3 is in a piece

	def names(self, **kw):
		out = self.w.call(assets.list, **kw)
		self.assertIsNotNone(out, self.w.site.error)
		return {a["id"] for a in out["items"]}

	def test_not_in_piece_lists_the_loose_finished_ones_only(self):
		self.assertEqual(self.names(not_in_piece=True), {"AST-L1"})  # L2 is held by v2 (MED-170), L3 by v2 (MED-177)

	def test_paid_mode_keeps_raw_material_cleared_for_paid(self):
		got = self.names(mode="paid")
		self.assertNotIn("AST-2", got)  # a story frame
		self.assertNotIn("AST-3", got)  # customer content, consent only Asked
		self.assertNotIn("AST-4", got)  # consent Given for Organic only
		self.assertIn("AST-1", got)  # a kitchen shot
		self.w.site.row("Studio Asset", "AST-4").update(consent_scope="Organic and paid")
		self.assertIn("AST-4", self.names(mode="paid"))
		self.assertIn("AST-2", self.names())  # no mode: as before


class TestPatch(unittest.TestCase):
	def test_the_three_founder_trial_reels_and_nothing_else(self):
		rows = [{"name": n, "stage": "Posted", "archived": 0} for n in ("PC-00272", "PC-00273", "PC-00274", "PC-00001")]
		self.assertEqual(patch.plan(rows), ["PC-00272", "PC-00273", "PC-00274"])
		rows[0]["stage"] = "Rejected"  # idempotent
		rows[1]["archived"] = 1
		self.assertEqual(patch.plan(rows), ["PC-00274"])
		self.assertEqual(patch.REASON, "Founder / co-founder trial footage: never used (Abdelrahman, 10 Dec 2026)")
