"""``today.get``: every line about a creative carries its picture, a line with no picture source carries none, and
the pictures cost no query per line (one read per kind of row, however many lines)."""

from __future__ import annotations

import unittest

from jarz_social.api.studio import today as api
from jarz_social.services.studio import today_thumbs
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, STORY
from jarz_social.tests.studio._today_world import TodayBase, dt
from jarz_social.tests.studio.contract import assert_matches_shape
from jarz_social.tests.studio.test_api_today_get import TestQueryCount

URL = "https://cdn.example.test/%s/thumb.jpg"
ACTUAL_URL = "https://scontent.example.test/1801.jpg"


class TestThumbs(TodayBase):
	def seed(self):
		super().seed()
		s = self.site
		for n in (2, 3, 4, 5):  # a file for the versions behind the lines
			s.add("Studio Media", name=f"MED-{n}", kind="image", thumb_url=URL % n, cdn_url=f"https://cdn.example.test/{n}/main.jpg")  # fmt: skip
		for version, n in (("PC-00175-v1", 2), ("PC-00101-v1", 3), ("PC-00140-v1", 4), ("PC-00112-v1", 5)):
			s.add("Studio Version Media", parent=version, parenttype="Studio Version", idx=1, media=f"MED-{n}")
		s.row("Studio Piece", "PC-00101").update(current_version="PC-00101-v1")
		s.add("Studio Version", name="PC-00101-v1", piece="PC-00101", kind="video", is_current=1)
		# the unplanned actual with the picture the pull stored, and one without
		s.row("Studio Actual", "instagram:1801").update(thumb_url=ACTUAL_URL)
		s.add("Studio Actual", name="instagram:1804", platform="instagram", kind="feed", posted_at=dt(24, 12), post=None, match="")  # fmt: skip
		# a signal about a post (an object, as the jobs write it), one about a piece (a list, as Claude writes it), one about nothing
		s.row("Studio Signal", "2026-11-25:paid:jobs-checks:gate1").update(ids_json='{"post": "SP-2026-00175"}')
		s.row("Studio Signal", "2026-11-25:ai:daily-run:ai1").update(ids_json='["PC-00140"]')
		s.row("Studio Signal", "2026-11-25:ai:daily-run:ai2").update(ids_json=None)
		# an ad with a version, and an ad with no creative
		s.row("Studio Ad", "AD-00013").update(version="PC-00175-v1")

	def get(self, role=FOUNDER):
		self.as_(role)
		return api.get()

	def thumb(self, out, key, id):
		return next(l for l in self.block(out, key)["lines"] if l["id"] == id)["thumb"]

	def test_posts_use_their_version_or_their_pieces_current_one(self):
		out = self.get()
		self.assertEqual(self.thumb(out, "didnt_go_out", "SP-2026-00175")["thumb_url"], URL % 2)
		self.assertEqual(self.thumb(out, "didnt_go_out", "SP-2026-00300")["thumb_url"], URL % 2)
		self.assertEqual(self.thumb(out, "reads_missing", "SP-2026-00190:72h")["thumb_url"], URL % 2)  # no version of its own
		self.assertEqual(self.thumb(out, "ready_to_post", "SP-2026-00221")["thumb_url"], URL % 4)

	def test_an_actual_uses_the_stored_picture_and_none_when_there_is_none(self):
		out = self.get()
		got = self.thumb(out, "unplanned", "instagram:1801")
		self.assertEqual((got["thumb_url"], got["url"], got["kind"], got["id"]), (ACTUAL_URL, ACTUAL_URL, "image", "instagram:1801"))
		self.assertIsNone(self.thumb(out, "unplanned", "instagram:1804"))

	def test_piece_lines_use_the_current_version(self):
		out = self.get(CREATOR)
		self.assertEqual(self.thumb(out, "due_today", "PC-00101")["thumb_url"], URL % 3)
		self.assertEqual(self.thumb(out, "sent_back", "PC-00112")["thumb_url"], URL % 5)
		self.assertIsNone(self.thumb(out, "due_today", "PC-00120"))  # a script: no version yet

	def test_ads_use_the_ads_version_and_none_without_a_creative(self):
		out = self.get(LEAD)
		self.assertEqual(self.thumb(out, "ads_due", "AD-00013:d7")["thumb_url"], URL % 2)
		self.assertIsNone(self.thumb(out, "ads_due", "AD-00015:d4"))

	def test_shoot_tomorrow_uses_the_piece_of_its_first_shot(self):
		out = self.get()
		self.assertEqual(self.thumb(out, "shoot_tomorrow", "SHOOT-0006")["thumb_url"], URL % 3)
		self.assertIsNone(self.thumb(out, "unconfirmed", "SHOOT-0004"))  # a shoot with no shots

	def test_signals_use_what_their_ids_point_at(self):
		out = self.get()
		self.assertEqual(self.thumb(out, "warnings", "2026-11-25:paid:jobs-checks:gate1")["thumb_url"], URL % 2)
		self.assertEqual(self.thumb(out, "advice", "2026-11-25:ai:daily-run:ai1")["thumb_url"], URL % 4)
		self.assertIsNone(self.thumb(out, "advice", "2026-11-25:ai:daily-run:ai2"))

	def test_decisions_and_summary_lines_have_none(self):
		out = self.get()
		self.assertIsNone(self.thumb(out, "decisions", "DEC-00007"))  # a decision stores no image
		self.assertIsNone(self.thumb(out, "ideas", "ideas"))

	def test_waiting_versions_keep_theirs(self):
		self.assertEqual(self.thumb(self.get(), "to_approve", "PC-00163-v2")["thumb_url"], URL % 1)

	def test_every_thumb_is_a_media_object_for_every_role(self):
		seen = 0
		for role in (FOUNDER, LEAD, CREATOR, STORY):
			for b in self.get(role)["blocks"]:
				for l in b["lines"]:
					if l["thumb"] is not None:
						assert_matches_shape(l["thumb"], "Media")
						seen += 1
		self.assertGreater(seen, 8)

	def test_more_lines_cost_no_more_queries(self):
		base = TestQueryCount.count(self, FOUNDER)
		s = self.site
		for i in range(15):
			n = 80 + i
			s.add("Studio Media", name=f"MED-X{i}", kind="image", thumb_url=URL % f"x{i}", cdn_url="https://cdn.example.test/x.jpg")  # fmt: skip
			s.add("Studio Piece", name=f"PC-0{n}", title=f"X{i}", format="reel", stage="Scheduled", current_version=f"PC-0{n}-v1", archived=0, parked=0, modified=dt(24, 9))  # fmt: skip
			s.add("Studio Version", name=f"PC-0{n}-v1", piece=f"PC-0{n}", kind="video", is_current=1)
			s.add("Studio Version Media", parent=f"PC-0{n}-v1", parenttype="Studio Version", idx=1, media=f"MED-X{i}")
			s.add("Social Post", name=f"SP-2026-09{n}", title=f"X{i}", studio_piece=f"PC-0{n}", studio_version=f"PC-0{n}-v1", studio_channel="Feed reel", status="Scheduled", posting_mode="By system", slot_time=dt(24, 20), caption_ready=1, caption="x")  # fmt: skip
			s.add("Studio Actual", name=f"instagram:9{i}", platform="instagram", kind="reel", posted_at=dt(24, 10), post=None, match="", thumb_url=f"https://scontent.example.test/9{i}.jpg")  # fmt: skip
		self.assertEqual(TestQueryCount.count(self, FOUNDER), base)


class TestSignalRefs(unittest.TestCase):
	def test_object_list_and_junk(self):
		refs = today_thumbs.signal_refs
		self.assertEqual(refs({"ids_json": '{"post": "SP-2026-1", "ad": "AD-00001"}'}), [("Social Post", "SP-2026-1"), ("Studio Ad", "AD-00001")])  # fmt: skip
		self.assertEqual(
			refs({"ids_json": '["PC-00001-v2", "PC-00001", "instagram:55", "other"]'}),
			[("Studio Version", "PC-00001-v2"), ("Studio Piece", "PC-00001"), ("Studio Actual", "instagram:55")],
		)
		self.assertEqual(refs({"ids_json": "not json"}), [])
		self.assertEqual(refs({"ids_json": None}), [])
		self.assertEqual(refs({"ids_json": "7"}), [])


if __name__ == "__main__":
	unittest.main()
