"""One post, two platforms: the TikTok part of every Instagram post, once per piece, folded twins, the wire fields."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.doctype.social_post import social_post as sp_mod
from jarz_social.migrate.transform import posts as tposts
from jarz_social.migrate.common import Ref
from jarz_social.services.studio import post_rules as r
from jarz_social.services.studio import words
from jarz_social.services.studio.wire import post as wire


class Doc(dict):
	"""The bits of a Social Post the TikTok rule reads."""

	def __getattr__(self, k):
		return self.get(k)

	def __setattr__(self, k, v):
		self[k] = v


def doc(**kw):
	base = {"studio_channel": "Feed reel", "studio_piece": "P1", "name": "SP-2", "status": "Draft", "post_to_tiktok": 1, "tiktok_status": ""}
	base.update(kw)
	return Doc(base)


class Part(unittest.TestCase):
	def run_part(self, d, before=None, claimed=False, importing=False):
		with patch.object(sp_mod.frappe.db, "exists", return_value="SP-1" if claimed else None), patch.object(sp_mod.flags, "importing", return_value=importing):
			sp_mod._apply_tiktok_part(d, before, d.get("post_to_tiktok"))
		return d

	def test_channels(self):
		for ch in r.IG_TIKTOK_CHANNELS:
			self.assertEqual(r.CHANNEL_MAP[ch]["post_to_tiktok"], 1, ch)
		self.assertEqual(r.CHANNEL_MAP["Story"]["post_to_tiktok"], 0)

	def test_first_post_of_a_piece_keeps_the_part(self):
		self.assertEqual(self.run_part(doc())["post_to_tiktok"], 1)

	def test_a_later_post_of_the_same_piece_does_not(self):
		self.assertEqual(self.run_part(doc(studio_channel="Trial reel → feed"), claimed=True)["post_to_tiktok"], 0)

	def test_a_story_never_goes_to_tiktok(self):
		d = self.run_part(doc(studio_channel="Story", post_to_tiktok=0))
		self.assertEqual(d["post_to_tiktok"], 0)

	def test_static_and_carousel_are_by_hand(self):
		for ch in ("Feed static", "Feed carousel"):
			self.assertEqual(self.run_part(doc(studio_channel=ch))["tiktok_status"], "By hand")
		self.assertEqual(self.run_part(doc())["tiktok_status"], "")

	def test_by_hand_mark_clears_when_the_part_moves_away(self):
		d = self.run_part(doc(studio_channel="Feed static", tiktok_status="By hand"), claimed=True)
		self.assertEqual((d["post_to_tiktok"], d["tiktok_status"]), (0, ""))

	def test_published_and_imported_posts_keep_what_they_had(self):
		d = self.run_part(doc(status="Published"), before=Doc(post_to_tiktok=0))
		self.assertEqual(d["post_to_tiktok"], 0)
		d = self.run_part(doc(post_to_tiktok=0), importing=True)
		self.assertEqual(d["post_to_tiktok"], 0)


class Fold(unittest.TestCase):
	def test_plan(self):
		posts = [
			{"name": "ig1", "studio_piece": "P1", "studio_channel": "Trial reel", "status": "Scheduled", "slot_time": "2026-12-01 20:00:00"},
			{"name": "ig2", "studio_piece": "P1", "studio_channel": "Trial reel → feed", "status": "Draft", "slot_time": "2026-12-05 20:00:00"},
			{"name": "tt1", "studio_piece": "P1", "studio_channel": "TikTok", "status": "Scheduled", "slot_time": "2026-12-01 21:00:00"},
			{"name": "tt2", "studio_piece": "P2", "studio_channel": "TikTok", "status": "Draft", "slot_time": "2026-12-01 21:00:00"},
			{"name": "ig3", "studio_piece": "P3", "studio_channel": "Feed reel", "status": "Published", "slot_time": "2026-11-01 20:00:00"},
			{"name": "tt3", "studio_piece": "P3", "studio_channel": "TikTok", "status": "Scheduled", "slot_time": "2026-11-01 21:00:00"},
			{"name": "tt4", "studio_piece": "P1", "studio_channel": "TikTok", "status": "Published", "slot_time": "2026-11-01 21:00:00"},
		]
		folds, left = r.plan_folds(posts)
		self.assertEqual(folds, [("tt1", "ig1")])  # the earliest Instagram post of the piece
		self.assertEqual(sorted(left), ["tt2", "tt3"])  # no Instagram post / only a published one: stays

	def test_importer_fold(self):
		def d(i, ch, status, piece="P1", slot="2026-12-01 20:00:00"):
			return {"legacy_id": i, "studio_channel": ch, "status": status, "workflow_state": status, "studio_piece": Ref("Studio Piece", piece), "slot_time": slot}

		docs = [d("a", "Feed reel", "Draft"), d("b", "TikTok", "Draft"), d("c", "TikTok", "Published", slot="2026-11-01 20:00:00")]
		added = []

		class P:
			def add(self, *a):
				added.append(a)

		self.assertEqual(tposts.fold_tiktok_twins(docs, P()), 1)
		self.assertEqual(docs[0]["post_to_tiktok"], 1)
		self.assertEqual((docs[1]["status"], docs[1]["skip_reason"]), ("Cancelled", "merged into a"))
		self.assertEqual(docs[2]["status"], "Published")
		self.assertEqual(len(added), 1)


class Wire(unittest.TestCase):
	def test_one_item_two_platforms(self):
		row = {"status": "Scheduled", "post_to_instagram": 1, "post_to_tiktok": 1}
		self.assertEqual(r.platforms(row), ["Instagram", "TikTok"])
		self.assertEqual(r.platform_status(row), {"Instagram": "planned", "TikTok": "planned"})

	def test_states(self):
		base = {"post_to_instagram": 1, "post_to_tiktok": 1}
		self.assertEqual(r.platform_status({**base, "status": "Published", "tiktok_status": "Sent"}), {"Instagram": "posted", "TikTok": "posted"})
		self.assertEqual(r.platform_status({**base, "status": "Published", "tiktok_status": "Failed"})["TikTok"], "failed")
		self.assertEqual(r.platform_status({**base, "status": "Scheduled", "tiktok_status": "By hand"})["TikTok"], "by hand")
		self.assertEqual(r.platform_status({"post_to_instagram": 0, "post_to_tiktok": 1, "status": "Failed"}), {"TikTok": "failed"})
		self.assertEqual(r.platform_status({"post_to_instagram": 1, "post_to_facebook": 0, "status": "Draft"}), {"Instagram": "planned"})

	def test_old_row_without_flags(self):
		self.assertEqual(wire.platform_fields({"name": "x"}), {"platforms": [], "platform_status": {}})

	def test_brief_and_summary_carry_it(self):
		row = {"name": "SP-1", "status": "Scheduled", "post_to_instagram": 1, "post_to_tiktok": 1, "slot_time": datetime(2026, 12, 1, 20)}
		self.assertEqual(wire.post_brief(row, wire.state_fields(row, "Approved", __import__("datetime").datetime(2026, 1, 1)))["platforms"], ["Instagram", "TikTok"])

	def test_after_approve_words(self):
		self.assertEqual(r.platforms_line(["Instagram", "TikTok"], words.line), "After you approve, it goes out on Instagram and TikTok.")
		self.assertEqual(r.platforms_line([], words.line), "")


if __name__ == "__main__":
	unittest.main()
