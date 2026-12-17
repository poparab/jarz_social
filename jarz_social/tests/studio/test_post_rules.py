"""Site-less tests for the Studio rules of Social Post (DATA_MODEL 5.1, 5.2, 12.3)."""

from __future__ import annotations

import unittest

from jarz_social.services.studio import post_rules as r


def _approval(**over):
	kw = dict(
		old_state="Checked",
		new_state="Scheduled",
		posting_mode="By system",
		studio_channel="Feed reel",
		studio_piece="PC-00001",
		studio_version="PC-00001-v1",
		review_outcome="Approved",
		posted_how=None,
	)
	kw.update(over)
	return r.approval_errors(**kw)


class ChannelMappingTests(unittest.TestCase):
	def test_every_channel_maps(self):
		expect = {
			"Feed reel": ("Reel", 0, 1, 1, 1, ""),
			"Trial reel": ("Reel", 1, 0, 1, 1, ""),
			"Trial reel → feed": ("Reel", 1, 0, 1, 1, "Graduate"),
			"Feed static": ("Image", 0, 0, 1, 1, ""),
			"Feed carousel": ("Carousel", 0, 0, 1, 1, ""),
			"TikTok": ("Reel", 0, 0, 0, 1, ""),
			"Story": ("Story", 0, 0, 1, 0, ""),
		}
		keys = ("post_type", "trial_reel", "share_to_feed", "post_to_instagram", "post_to_tiktok", "graduation_flag")
		for channel, vals in expect.items():
			with self.subTest(channel=channel):
				f = r.channel_fields(channel)
				self.assertEqual(tuple(f[k] for k in keys), vals)
		for channel in expect:  # the old system posted to Instagram only: every Studio channel sets Facebook to 0 explicitly
			self.assertEqual(r.channel_fields(channel)["post_to_facebook"], 0, channel)

	def test_blank_or_unknown_channel_sets_nothing(self):
		self.assertIsNone(r.channel_fields(""))
		self.assertIsNone(r.channel_fields(None))
		self.assertIsNone(r.channel_fields("Podcast"))

	def test_returned_dict_is_a_copy(self):
		r.channel_fields("Feed reel")["post_type"] = "X"
		self.assertEqual(r.channel_fields("Feed reel")["post_type"], "Reel")


class LinkRuleTests(unittest.TestCase):
	def test_channel_required_with_piece_or_version(self):
		self.assertIsNotNone(r.channel_required_error("PC-1", None, ""))
		self.assertIsNotNone(r.channel_required_error(None, "PC-1-v1", None))
		self.assertIsNone(r.channel_required_error("PC-1", None, "Story"))
		self.assertIsNone(r.channel_required_error(None, None, None))

	def test_version_must_belong_to_piece(self):
		self.assertIsNone(r.version_link_error("PC-1", "PC-1-v2", "PC-1"))
		self.assertIsNotNone(r.version_link_error("PC-1", "PC-2-v1", "PC-2"))
		self.assertIsNone(r.version_link_error(None, "PC-2-v1", "PC-2"))
		self.assertIsNone(r.version_link_error("PC-1", None, None))

	def test_channel_against_format(self):
		ok = [
			("Feed reel", "reel"),
			("Feed reel", "trial"),
			("Trial reel", "trial"),
			("TikTok", "reel"),
			("Feed static", "static"),
			("Feed carousel", "carousel"),
			("Story", "story"),
		]
		bad = [
			("Feed static", "reel"),
			("Story", "carousel"),
			("Feed carousel", "static"),
			("TikTok", "trial"),
			("Feed reel", "story"),
		]
		for ch, fmt in ok:
			self.assertIsNone(r.channel_format_error(ch, fmt, None), (ch, fmt))
		for ch, fmt in bad:
			self.assertIsNotNone(r.channel_format_error(ch, fmt, None), (ch, fmt))

	def test_channel_against_use(self):
		self.assertIsNotNone(r.channel_format_error("Trial reel", "reel", "Feed only"))
		self.assertIsNotNone(r.channel_format_error("Trial reel → feed", "trial", "Paid only"))
		for use in ("Trial only", "Trial + paid", "Feed + paid"):
			self.assertIsNone(r.channel_format_error("Trial reel", "trial", use), use)
		self.assertIsNotNone(r.channel_format_error("Feed reel", "reel", "Trial only"))
		self.assertIsNotNone(r.channel_format_error("TikTok", "reel", "Trial + paid"))
		self.assertIsNone(r.channel_format_error("Feed reel", "reel", "Feed only"))
		self.assertIsNone(r.channel_format_error("Feed reel", "reel", ""))  # a blank use is allowed

	def test_claude_posts_never_by_hand(self):
		self.assertTrue(r.hand_posting_errors("claude", "By hand"))
		self.assertFalse(r.hand_posting_errors("claude", "By system"))
		self.assertFalse(r.hand_posting_errors("creators", "By hand"))

	def test_cancel_needs_reason_only_for_studio_posts(self):
		self.assertIsNotNone(r.cancel_error("Draft", "Cancelled", "  ", True))
		self.assertIsNone(r.cancel_error("Draft", "Cancelled", "no flavour", True))
		self.assertIsNone(r.cancel_error("Draft", "Cancelled", "", False))  # a pre-Studio post
		self.assertIsNone(r.cancel_error("Cancelled", "Cancelled", "", True))


class ApprovalRuleTests(unittest.TestCase):
	def test_system_post_needs_approved_version_to_schedule(self):
		self.assertEqual(_approval(), [])
		self.assertTrue(_approval(review_outcome=""))
		self.assertTrue(_approval(review_outcome="Fix"))
		self.assertTrue(_approval(studio_version=None, review_outcome=None))

	def test_checked_needs_approved_too(self):
		self.assertTrue(_approval(old_state="Draft", new_state="Checked", review_outcome=""))
		self.assertEqual(_approval(old_state="Draft", new_state="Checked"), [])

	def test_hand_posted_story_needs_no_outcome(self):
		for new in ("Checked", "Scheduled", "Published"):
			with self.subTest(new=new):
				self.assertEqual(
					_approval(new_state=new, studio_channel="Story", posting_mode="By hand", review_outcome=""), []
				)

	def test_system_story_needs_no_outcome_either(self):
		for new in ("Checked", "Scheduled", "Published"):
			with self.subTest(new=new):
				self.assertEqual(
					_approval(new_state=new, studio_channel="Story", posting_mode="By system", review_outcome=""), []
				)
		self.assertFalse(r.review_required("By system", "Story"))
		self.assertFalse(r.review_required("By hand", "Story"))
		self.assertTrue(r.review_required("By system", "Feed reel"))

	def test_hand_posted_non_story_still_needs_approval_to_publish(self):
		errs = _approval(
			old_state="Scheduled",
			new_state="Published",
			studio_channel="Feed static",
			posting_mode="By hand",
			review_outcome="",
		)
		self.assertEqual(errs, ["This piece is not approved yet, so it cannot be posted."])

	def test_account_match_publishes_without_approval(self):
		self.assertEqual(
			_approval(old_state="Draft", new_state="Published", review_outcome="", posted_how="matched"), []
		)

	def test_post_without_studio_link_is_never_affected(self):
		self.assertEqual(_approval(studio_piece=None, studio_version=None, studio_channel=None, review_outcome=None), [])

	def test_no_state_change_no_error(self):
		self.assertEqual(_approval(old_state="Scheduled", new_state="Scheduled", review_outcome=""), [])


class StoryTests(unittest.TestCase):
	def test_one_to_twenty_frames(self):
		self.assertIsNotNone(r.story_asset_error(0))
		for n in (1, 2, 20):
			self.assertIsNone(r.story_asset_error(n), n)
		self.assertIsNotNone(r.story_asset_error(21))

	def test_story_state_from_frames(self):
		def f(status, reason=""):
			return {"status": status, "reason": reason}

		self.assertEqual(r.story_post_state([]), ("Open", ""))
		self.assertEqual(r.story_post_state([f("posted"), f("")]), ("Open", ""))
		self.assertEqual(r.story_post_state([f("posted"), f("skipped", "blurry")]), ("Published", ""))
		self.assertEqual(
			r.story_post_state([f("skipped", "blurry"), f("skipped", "blurry"), f("skipped", "off brand")]),
			("Cancelled", "blurry; off brand"),
		)

	def test_reopened_frame_reopens(self):
		self.assertEqual(r.story_post_state([{"status": "posted"}, {"status": None}])[0], "Open")


class LegacyMappingTests(unittest.TestCase):
	def test_status_mapping(self):
		self.assertEqual(r.map_legacy_status("planned", 0), "Draft")
		self.assertEqual(r.map_legacy_status("posted", 0), "Published")
		self.assertEqual(r.map_legacy_status("skipped", 0), "Cancelled")
		self.assertIsNone(r.map_legacy_status("planned", 1))
		self.assertIsNone(r.map_legacy_status("posted", 1))
		self.assertIsNone(r.map_legacy_status("weird", 0))

	def test_mapped_values_are_real_statuses(self):
		for old in ("planned", "posted", "skipped"):
			self.assertIn(r.map_legacy_status(old, 0), r.POST_STATUSES)

	def test_posted_how(self):
		self.assertEqual(r.legacy_posted_how("instagram"), "matched")
		self.assertEqual(r.legacy_posted_how("claude"), "system")
		self.assertEqual(r.legacy_posted_how("server"), "system")
		self.assertEqual(r.legacy_posted_how("reem"), "hand")


class PostAssetRowsTests(unittest.TestCase):
	def test_rows_from_media(self):
		rows = r.asset_rows_from_media(
			[
				{
					"name": "MED-1",
					"kind": "video",
					"feed_url": "https://f/1.mp4",
					"cdn_url": "https://c/1.mp4",
					"width": 1080,
					"height": 1920,
					"duration_s": 12.5,
					"bytes": 99,
				},
				{"name": "MED-2", "kind": "image", "feed_url": "", "cdn_url": "https://c/2.jpg", "width": None},
				{"name": "MED-3", "kind": "image", "feed_url": None, "cdn_url": None},
			]
		)
		self.assertEqual([x["studio_media"] for x in rows], ["MED-1", "MED-2"])
		self.assertEqual(rows[0]["url"], "https://f/1.mp4")
		self.assertEqual(rows[0]["media_type"], "VIDEO")
		self.assertEqual((rows[0]["width"], rows[0]["duration_s"], rows[0]["size_bytes"]), (1080, 12.5, 99))
		self.assertEqual(rows[1]["url"], "https://c/2.jpg")
		self.assertEqual(rows[1]["media_type"], "IMAGE")
		self.assertEqual(rows[1]["width"], 0)

	def test_empty(self):
		self.assertEqual(r.asset_rows_from_media(None), [])


class MediaForLangTests(unittest.TestCase):
	def test_bilingual_keeps_one_language_and_shared_rows(self):
		rows = [{"media": "E1", "lang": "en"}, {"media": "S", "lang": ""}, {"media": "A1", "lang": "ar"}]
		self.assertEqual(r.media_for_lang(rows), ["S", "A1"])
		self.assertEqual(r.media_for_lang(rows, "en"), ["E1", "S"])
		self.assertEqual(r.media_for_lang(rows, "fr"), ["S", "A1"])  # anything else reads as the default, Arabic

	def test_bilingual_carousel_keeps_slide_order(self):
		rows = [{"media": f"E{i}", "lang": "en"} for i in range(3)] + [{"media": f"A{i}", "lang": "ar"} for i in range(3)]
		self.assertEqual(r.media_for_lang(rows), ["A0", "A1", "A2"])

	def test_single_language_or_unmarked_is_whole(self):
		self.assertEqual(r.media_for_lang([{"media": "A", "lang": "en"}, {"media": "B", "lang": "en"}], "ar"), ["A", "B"])
		self.assertEqual(r.media_for_lang([{"media": "A", "lang": None}, {"media": "B"}]), ["A", "B"])
		self.assertEqual(r.media_for_lang([{"media": None, "lang": "ar"}]), [])
		self.assertEqual(r.media_for_lang(None), [])


class LabelsFromPieceTests(unittest.TestCase):
	def test_fills_only_empty_fields_from_set_piece_fields(self):
		self.assertEqual(r.labels_from_piece({"persona": "", "situation": " "}, {"persona": "self", "situation": "desk"}), {"persona": "self", "situation": "desk"})
		self.assertEqual(r.labels_from_piece({"persona": "household", "situation": None}, {"persona": "self", "situation": "desk"}), {"situation": "desk"})
		self.assertEqual(r.labels_from_piece({}, {"persona": "", "situation": None}), {})
		self.assertEqual(r.labels_from_piece({}, None), {})


if __name__ == "__main__":
	unittest.main()
