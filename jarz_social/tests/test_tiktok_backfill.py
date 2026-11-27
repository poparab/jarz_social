"""TikTok backfill: the one-post-two-platforms rule applied to posts that already exist (the old-Studio import).
Runs without a site: the rule is pure (``post_rules.plan_tiktok_backfill``), the patch and the importer step are driven with
stand-ins."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic
from jarz_social.migrate.common import Ref
from jarz_social.migrate.transform import posts as tposts
from jarz_social.services.studio import post_rules as r

NOW = "2026-11-27 12:00:00"
FUT = "2026-12-01 20:00:00"
FUT2 = "2026-12-05 20:00:00"
PAST = "2026-11-01 20:00:00"


def p(name, channel="Feed reel", piece="P1", status="Draft", slot=FUT, **kw):
	base = {
		"name": name, "studio_piece": piece, "studio_channel": channel, "status": status, "slot_time": slot,
		"post_to_tiktok": 0, "tiktok_status": "", "tiktok_publish_id": None, "ig_media_id": None, "posted_how": None,
	}  # fmt: skip
	base.update(kw)
	return base


class Rule(unittest.TestCase):
	def plan(self, posts):
		return dict(r.plan_tiktok_backfill(posts, NOW))

	def test_feed_and_trial_reels_get_it(self):
		got = self.plan([p("a", "Feed reel", "P1"), p("b", "Trial reel", "P2"), p("c", "Trial reel → feed", "P3")])
		self.assertEqual(got, {"a": "", "b": "", "c": ""})

	def test_static_and_carousel_get_it_by_hand(self):
		got = self.plan([p("s", "Feed static", "P1"), p("c", "Feed carousel", "P2")])
		self.assertEqual(got, {"s": "By hand", "c": "By hand"})

	def test_story_does_not(self):
		self.assertEqual(self.plan([p("st", "Story")]), {})

	def test_only_the_first_instagram_post_of_a_piece(self):
		got = self.plan([p("late", "Trial reel → feed", slot=FUT2), p("early", "Trial reel", slot=FUT)])
		self.assertEqual(list(got), ["early"])

	def test_first_post_gone_out_leaves_the_piece_alone(self):
		got = self.plan([p("done", status="Published", slot=PAST, ig_media_id="1"), p("next", "Trial reel → feed", slot=FUT)])
		self.assertEqual(got, {})

	def test_piece_already_on_tiktok_gets_nothing(self):
		for done in (
			p("t", "TikTok", status="Published", slot=PAST, tiktok_publish_id="x", post_to_tiktok=1),
			p("t", "Feed reel", status="Published", slot=PAST, post_to_tiktok=1, tiktok_status="Sent"),
			p("t", "TikTok", status="Scheduled", slot=FUT, post_to_tiktok=1),
			p("t", "TikTok", status="Published", slot=PAST, tiktok_publish_id="9"),
		):
			self.assertEqual(self.plan([done, p("a", "Trial reel → feed")]), {}, done)

	def test_past_cancelled_published_untouched(self):
		for row in (
			p("a", slot=PAST),
			p("a", status="Cancelled"),
			p("a", status="Published", slot=PAST),
			p("a", status="Publishing"),
			p("a", ig_media_id="17"),
			p("a", posted_how="hand"),
			p("a", slot=None),
		):
			self.assertEqual(self.plan([row]), {}, row)

	def test_cancelled_first_post_does_not_hold_the_piece(self):
		self.assertEqual(list(self.plan([p("x", status="Cancelled", slot=PAST), p("a")])), ["a"])

	def test_no_piece_or_tiktok_channel_untouched(self):
		self.assertEqual(self.plan([p("a", piece=None), p("t", "TikTok", status="Draft", post_to_tiktok=1, piece="P9")]), {})

	def test_datetime_slots(self):
		from datetime import datetime

		self.assertEqual(r.plan_tiktok_backfill([p("a", slot=datetime(2026, 12, 1, 20))], datetime(2026, 11, 27, 12)), [("a", "")])

	def test_idempotent(self):
		rows = [p("a", "Feed static"), p("b", "Feed reel", "P2")]
		first = r.plan_tiktok_backfill(rows, NOW)
		for name, st in first:
			next(x for x in rows if x["name"] == name).update(post_to_tiktok=1, tiktok_status=st)
		self.assertEqual(len(first), 2)
		self.assertEqual(r.plan_tiktok_backfill(rows, NOW), [])

	def test_facebook_stays_off(self):
		self.assertTrue(all(row["post_to_facebook"] == 0 for row in r.CHANNEL_MAP.values()))


class Patch(unittest.TestCase):
	def test_patch_writes_only_the_two_fields_and_is_idempotent(self):
		from jarz_social.patches import tiktok_backfill as pat

		store = {"a": p("a", "Feed static"), "b": p("b", "Feed reel", "P2", slot=PAST), "s": p("s", "Story", "P3")}
		writes = []

		def get_all(doctype, **kw):
			return [dict(v) for v in store.values()]

		def set_value(doctype, name, values, update_modified=True):
			writes.append((name, dict(values), update_modified))
			store[name].update(values)

		with patch.object(pat.frappe, "get_all", get_all, create=True), patch.object(
			pat.frappe.db, "set_value", set_value, create=True
		), patch.object(pat.frappe.db, "commit", lambda: None, create=True), patch.object(pat, "cairo_now", lambda: NOW):
			pat.execute()
			pat.execute()
		self.assertEqual(writes, [("a", {"post_to_tiktok": 1, "tiktok_status": "By hand"}, False)])


class Importer(unittest.TestCase):
	def test_importer_applies_the_rule_and_reimport_keeps_it(self):
		def d(i, ch, status="Draft", piece="P1", slot=FUT):
			return {"legacy_id": i, "studio_channel": ch, "status": status, "workflow_state": status, "studio_piece": Ref("Studio Piece", piece), "slot_time": slot, "post_to_tiktok": 0}

		class P:
			def add(self, *a):
				pass

		for _ in range(2):  # a re-import transforms the same data again and gets the same result
			docs = [d("a", "Feed carousel"), d("b", "Trial reel → feed", slot=FUT2), d("s", "Story", piece="P2"), d("o", "Feed reel", "Published", "P3", PAST)]
			self.assertEqual(tposts.backfill_tiktok_part(docs, NOW, P()), 1)
			self.assertEqual([x["post_to_tiktok"] for x in docs], [1, 0, 0, 0])
			self.assertEqual(docs[0]["tiktok_status"], "By hand")
		self.assertEqual(tposts.backfill_tiktok_part(docs, None, P()), 0)


class Approval(unittest.TestCase):
	def test_tiktok_fields_are_not_hashed(self):
		self.assertNotIn("post_to_tiktok", logic.HASH_FIELDS)
		self.assertNotIn("tiktok_status", logic.HASH_FIELDS)

	def test_approved_post_stays_approved(self):
		values = {"post_type": "Reel", "caption": "hi", "slot_time": FUT, "trial_reel": 0, "post_to_facebook": 0, "post_to_instagram": 1, "post_to_tiktok": 0}
		urls = ["https://x/a.mp4"]
		approved = logic.compute_content_hash(values, urls)
		after = logic.compute_content_hash({**values, "post_to_tiktok": 1, "tiktok_status": "By hand"}, urls)
		self.assertEqual(approved, after)
		self.assertFalse(logic.needs_revert("Scheduled", after, approved))
