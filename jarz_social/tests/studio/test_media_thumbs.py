"""Thumbs and posters of Studio media (contract 1.19): ``media.missing_thumbs`` and ``service.media_thumb_set``."""

from __future__ import annotations

import unittest

from jarz_social.api.studio import media as media_api
from jarz_social.api.studio import service
from jarz_social.services.studio import media_api as upload_rules
from jarz_social.services.studio import media_thumbs as rules
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

CDN = "https://cdn.example.test/review/"


def med(n):
	return f"MED-T{n:05d}"


class Base(ServiceBase):
	def setUp(self):
		super().setUp()
		self.mk(1, "image")  # no thumb
		self.mk(2, "image", thumb_url=CDN + "t2.jpg")  # has a thumb
		self.mk(3, "image", thumb_url=CDN + "m3.jpg")  # "thumb" is the original itself: still missing
		self.mk(4, "video")  # needs both
		self.mk(5, "video", thumb_url=CDN + "t5.jpg")  # needs a poster only
		self.mk(6, "video", thumb_url=CDN + "t6.jpg", poster_url=CDN + "p6.jpg")  # complete
		self.mk(7, "audio")  # never listed
		for n in (101, 102):  # uploaded thumbs (purpose thumb)
			self.site.add("Studio Media", name=med(n), kind="image", cdn_url=CDN + f"thumbs/{n}.jpg", storage="s3", s3_key=f"review/2026-12-12-thumb-3f9a1c0b7d2e/{n}.jpg")

	def mk(self, n, kind, **kw):
		kw.setdefault("cdn_url", CDN + f"m{n}." + ("mp4" if kind == "video" else "jpg"))
		self.site.add("Studio Media", name=med(n), kind=kind, storage="s3", **kw)

	def listed(self, **kw):
		self.site.response.clear()
		return media_api.missing_thumbs(**kw)

	def mine(self, page):
		return [i["media"]["id"] for i in page["items"] if i["media"]["id"].startswith("MED-T")]


class TestMissingThumbs(Base):
	def test_needs_rules(self):
		self.assertEqual(rules.needs({"kind": "image", "cdn_url": "u", "thumb_url": None}), (True, False))
		self.assertEqual(rules.needs({"kind": "image", "cdn_url": "u", "thumb_url": "u"}), (True, False))
		self.assertEqual(rules.needs({"kind": "image", "cdn_url": "u", "thumb_url": "t"}), (False, False))
		self.assertEqual(rules.needs({"kind": "video", "cdn_url": "u", "thumb_url": "t", "poster_url": None}), (False, True))
		self.assertEqual(rules.needs({"kind": "video", "cdn_url": "u", "thumb_url": "t", "poster_url": "u"}), (False, True))
		self.assertEqual(rules.needs({"kind": "audio", "cdn_url": "u"}), (False, False))
		self.assertEqual(rules.needs({"kind": "image", "cdn_url": "", "thumb_url": None}), (False, False))

	def test_the_bot_lists_what_is_missing_in_name_order(self):
		self.bot()
		page = self.listed(limit=200)
		assert_matches_shape(page, "media.missing_thumbs")
		self.assertEqual(self.mine(page), [med(1), med(3), med(4), med(5)])
		flags = {i["media"]["id"]: (i["needs_thumb"], i["needs_poster"]) for i in page["items"]}
		self.assertEqual((flags[med(1)], flags[med(3)], flags[med(4)], flags[med(5)]), ((True, False), (True, False), (True, True), (False, True)))
		self.assertIsNone(page["next"])

	def test_paging_walks_every_row_once(self):
		self.bot()
		seen, after = [], None
		for _ in range(40):
			page = self.listed(limit=1, after=after)
			assert_matches_shape(page, "media.missing_thumbs")
			seen += [i["media"]["id"] for i in page["items"]]
			after = page["next"]
			if not after:
				break
		self.assertEqual([s for s in seen if s.startswith("MED-T")], [med(1), med(3), med(4), med(5)])
		self.assertEqual(len(seen), len(set(seen)))

	def test_kind_filter_and_bad_input(self):
		self.bot()
		self.assertEqual(self.mine(self.listed(kind="video", limit=200)), [med(4), med(5)])
		self.assertIsNone(self.listed(kind="audio"))
		self.assertFails("VALIDATION", 422, "kind")
		self.assertIsNone(self.listed(limit=0))
		self.assertFails("VALIDATION", 422, "limit")
		self.assertIsNone(self.listed(after="not-a-cursor"))
		self.assertFails("VALIDATION", 422, "after")

	def test_only_the_bot_may_ask(self):
		for who in ("abdelrahman", "ali"):
			self.person(who)
			self.assertIsNone(self.listed())
			self.assertFails("NOT_PERMITTED", 403)
		self.robot()
		self.assertIsNone(self.listed())
		self.assertFails("NOT_PERMITTED", 403)

	def test_reading_works_in_shadow_mode(self):
		self.shadow()
		self.site.login("studio-bot@jarz.test", ["Studio Service", "Desk User"], mode="Shadow")
		assert_matches_shape(self.listed(), "media.missing_thumbs")


class TestThumbSet(Base):
	def put(self, media, thumb=None, poster=None, **kw):
		self.bot()
		return self.call(service.media_thumb_set, media_id=media, thumb_media_id=thumb, poster_media_id=poster, **kw)

	def test_it_files_a_thumb_on_an_image(self):
		out = self.put(med(1), thumb=med(101))
		assert_matches_shape(out, "service.media_thumb_set")
		self.assertEqual(out["thumb_url"], CDN + "thumbs/101.jpg")
		self.assertIsNone(out["poster_url"])
		self.assertEqual(self.site.row("Studio Media", med(1))["thumb_url"], CDN + "thumbs/101.jpg")
		self.assertNotIn(med(1), self.mine(self.listed(limit=200)))

	def test_an_original_used_as_its_own_thumb_is_replaced(self):
		self.put(med(3), thumb=med(101))
		self.assertEqual(self.site.row("Studio Media", med(3))["thumb_url"], CDN + "thumbs/101.jpg")

	def test_a_video_gets_thumb_and_poster_from_one_picture(self):
		out = self.put(med(4), thumb=med(101), poster=med(101))
		self.assertEqual((out["thumb_url"], out["poster_url"]), (CDN + "thumbs/101.jpg",) * 2)
		self.assertNotIn(med(4), self.mine(self.listed(limit=200)))

	def test_a_poster_alone_leaves_the_thumb_as_it_was(self):
		out = self.put(med(5), poster=med(102))
		self.assertEqual((out["thumb_url"], out["poster_url"]), (CDN + "t5.jpg", CDN + "thumbs/102.jpg"))

	def test_a_real_thumb_is_never_overwritten(self):
		self.assertIsNone(self.put(med(2), thumb=med(101)))
		self.assertFails("ALREADY_DONE", 409)
		self.assertEqual(self.site.row("Studio Media", med(2))["thumb_url"], CDN + "t2.jpg")

	def test_a_repeat_with_the_same_request_id_answers_the_first_time_again(self):
		first = self.put(med(1), thumb=med(101), request_id="same")
		again = self.put(med(1), thumb=med(101), request_id="same")
		self.assertEqual(first, again)

	def test_a_second_try_with_another_request_id_is_already_done(self):
		self.put(med(1), thumb=med(101))
		self.assertIsNone(self.put(med(1), thumb=med(102)))
		self.assertFails("ALREADY_DONE", 409)
		self.assertEqual(self.site.row("Studio Media", med(1))["thumb_url"], CDN + "thumbs/101.jpg")

	def test_bad_input_is_refused(self):
		for args, code, status, field in (
			({"media": "MED-NOPE", "thumb": med(101)}, "NOT_FOUND", 404, None),
			({"media": med(7), "thumb": med(101)}, "NOT_FOUND", 404, None),  # audio
			({"media": med(1)}, "VALIDATION", 422, "thumb_media_id"),
			({"media": med(1), "thumb": "MED-NOPE"}, "VALIDATION", 422, "thumb_media_id"),
			({"media": med(1), "thumb": med(4)}, "VALIDATION", 422, "thumb_media_id"),  # a video is not a picture
			({"media": med(1), "thumb": med(1)}, "ALREADY_DONE", 409, None),  # itself
			({"media": med(1), "thumb": med(101), "poster": med(101)}, "VALIDATION", 422, "poster_media_id"),  # image has no poster
		):
			with self.subTest(args=args):
				self.assertIsNone(self.put(args["media"], args.get("thumb"), args.get("poster")))
				self.assertFails(code, status, field)

	def test_nothing_was_written_after_a_refusal(self):
		self.put(med(1), thumb=med(4))
		self.assertIsNone(self.site.row("Studio Media", med(1)).get("thumb_url"))

	def test_people_and_the_robot_are_refused(self):
		self.person("ali")
		self.assertIsNone(service.media_thumb_set(media_id=med(1), thumb_media_id=med(101), request_id="x"))
		self.assertFails("NOT_PERMITTED", 403)

	def test_the_thumb_purpose_is_an_image_only_upload(self):
		self.assertIn("thumb", upload_rules.PURPOSES)
		self.assertEqual(upload_rules.upload_errors("a.jpg", "image/jpeg", 1000, "thumb", None), [])
		self.assertTrue(upload_rules.upload_errors("a.mp4", "video/mp4", 1000, "thumb", None))
		self.assertEqual(upload_rules.build_key("thumb", "a.jpg", "2026-12-12", "ab12"), "review/2026-12-12-thumb-ab12/a.jpg")


if __name__ == "__main__":
    unittest.main()
