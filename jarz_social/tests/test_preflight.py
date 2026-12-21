"""preflight: text rules, Arabic normalisation, asset rules, image conversion. Site-less."""

from __future__ import annotations

import io
import sys
import types
import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import media_probe, preflight
from jarz_social.tests import test_media_probe as tm


def settings(**kw):
	base = dict(max_caption_chars=2200, max_hashtags=30, max_emojis=30, banned_words=[])
	base.update(kw)
	return NS(**base)


def post(**kw):
	base = dict(
		name="SP-2026-00001", post_type="Reel", caption="Fresh jars today", first_comment="",
		persona="Student", situation="Exam week", collaborators="", alt_text="", user_tags="",
		cover_url="", trial_reel=0, assets=[],
	)
	base.update(kw)
	return NS(**base)


def asset(url="https://cdn.test/a.mp4", media_type="VIDEO", **kw):
	return NS(url=url, media_type=media_type, original_url="", width=0, height=0, duration_s=0, codec="", size_bytes=0, check_note="", **kw)


OK_URL = {"ok": True, "status": 200, "content_type": "video/mp4", "size": 1000, "error": ""}


def good_video_info(**kw):
	info = {"ok": True, "error": "", "size_bytes": 20_000_000, "moov_at_end": False, "duration_s": 20.0,
		"width": 1080, "height": 1920, "rotation": 0, "codec": "avc1", "transfer": 1, "hdr": "", "vfr": False, "fps": 30.0}
	info.update(kw)
	return info


class Base(unittest.TestCase):
	def run_pf(self, doc, st=None, url=OK_URL, video=None):
		st = st or settings()
		with patch.object(preflight.frappe, "get_cached_doc", create=True, return_value=st), \
			patch.object(preflight.media_probe, "check_url", return_value=url), \
			patch.object(preflight.media_probe, "probe_video", return_value=video or good_video_info()):
			return preflight.run_preflight(doc)


class TestNormalise(unittest.TestCase):
	def test_tashkeel_tatweel_removed(self):
		self.assertEqual(preflight.normalise_arabic("مُحَمَّد"), "محمد")
		self.assertEqual(preflight.normalise_arabic("كــــريم"), "كريم")

	def test_alef_yaa_taa_marbuta(self):
		self.assertEqual(preflight.normalise_arabic("أحمد إبراهيم آمنة"), preflight.normalise_arabic("احمد ابراهيم امنه"))
		self.assertEqual(preflight.normalise_arabic("مستشفى"), preflight.normalise_arabic("مستشفي"))
		self.assertEqual(preflight.normalise_arabic("حلاوة"), "حلاوه")

	def test_english_casefold(self):
		self.assertEqual(preflight.normalise_arabic("  HeLLo   World "), "hello world")


class TestBanned(unittest.TestCase):
	rows = [NS(word="cure", kind="HOLD claim", reason="health"), NS(word="free", kind="Banned", reason=""),  # noqa: RUF012
		NS(word="دَواء", kind="HOLD claim", reason=""), NS(word="أفضل", kind="Banned", reason="")]

	def test_english_word_boundary(self):
		self.assertEqual(preflight.find_banned("Secure your jar", self.rows), [])
		self.assertEqual(preflight.find_banned("Freedom for all", self.rows), [])
		hits = preflight.find_banned("It's FREE, today!", self.rows)
		self.assertEqual(hits[0][0], "free")

	def test_arabic_substring_with_normalisation(self):
		hits = preflight.find_banned("هذا هو الدواء السحري", self.rows)
		self.assertEqual([h[0] for h in hits], ["دَواء"])
		hits = preflight.find_banned("احسن واﻷفضل", self.rows)  # glued prefix + alef variant
		self.assertEqual([h[0] for h in hits], ["أفضل"])

	def test_arabic_variant_spelling_matches(self):
		hits = preflight.find_banned("افضل منتج", self.rows)
		self.assertEqual([h[0] for h in hits], ["أفضل"])


class TestCounters(unittest.TestCase):
	def test_hashtags_arabic_and_english(self):
		self.assertEqual(preflight.count_hashtags("a #one #تمر_هندي b #Two"), 3)
		self.assertEqual(preflight.count_hashtags("price 5#"), 0)

	def test_emojis_with_zwj_and_flags(self):
		self.assertEqual(preflight.count_emojis("hi 😀😀 ❤️"), 3)
		self.assertEqual(preflight.count_emojis("👨‍👩‍👧 🇪🇬"), 2)
		self.assertEqual(preflight.count_emojis("plain text 123"), 0)

	def test_mentions(self):
		self.assertEqual(preflight.count_mentions("@a @b.c mail me@x.com"), 2)


class TestTextRules(Base):
	def test_clean_reel_passes(self):
		d = post(assets=[asset()])
		ok, rep = self.run_pf(d)
		self.assertTrue(ok, rep)
		self.assertEqual(d.preflight_ok, 1)
		self.assertIn("All checks passed", rep)

	def test_caption_too_long(self):
		ok, rep = self.run_pf(post(caption="x" * 2300, assets=[asset()]))
		self.assertFalse(ok)
		self.assertIn("2300 characters", rep)
		self.assertIn("Must fix", rep)

	def test_settings_lower_limit_applies(self):
		ok, rep = self.run_pf(post(caption="x" * 300, assets=[asset()]), st=settings(max_caption_chars=200))
		self.assertFalse(ok)

	def test_hashtag_and_emoji_limits(self):
		cap = " ".join(f"#t{i}" for i in range(31)) + " " + "😀" * 31
		ok, rep = self.run_pf(post(caption=cap, assets=[asset()]))
		self.assertFalse(ok)
		self.assertIn("31 hashtags", rep)
		self.assertIn("31 emojis", rep)

	def test_banned_and_hold_are_errors_in_caption_and_first_comment(self):
		st = settings(banned_words=[NS(word="cure", kind="HOLD claim", reason="health"), NS(word="free", kind="Banned", reason="")])
		ok, rep = self.run_pf(post(caption="a cure", first_comment="FREE jars", assets=[asset()]), st=st)
		self.assertFalse(ok)
		self.assertIn("on hold", rep)
		self.assertIn("banned word", rep)
		self.assertIn("first comment", rep)

	def test_persona_and_situation_required(self):
		ok, rep = self.run_pf(post(persona="", situation=" ", assets=[asset()]))
		self.assertFalse(ok)
		self.assertIn("Persona", rep)
		self.assertIn("Situation", rep)

	def test_a_story_is_not_stopped_for_persona_or_situation(self):
		# 20 Dec 2026: the 124 loaded stories had neither, so all stayed Draft and never reached the poster's list
		ok, rep = self.run_pf(post(post_type="Story", persona="", situation="", assets=[asset()]))
		self.assertTrue(ok, rep)
		self.assertIn("Persona", rep)  # still said, as a warning

	def test_collaborators_limit_and_alt_on_reel(self):
		ok, rep = self.run_pf(post(collaborators="a,b,c,d", alt_text="x", assets=[asset()]))
		self.assertFalse(ok)
		self.assertIn("4 collaborators", rep)
		self.assertIn("Alt text is ignored", rep)

	def test_errors_listed_before_warnings(self):
		ok, rep = self.run_pf(post(caption="", persona="", assets=[asset()]))
		self.assertLess(rep.index("Must fix"), rep.index("### Check"))

	def test_bad_user_tags(self):
		ok, rep = self.run_pf(post(post_type="Image", user_tags="not json", assets=[asset("https://c/a.jpg", "IMAGE")]))
		self.assertIn("User tags", rep)


class TestAssetRules(Base):
	def test_counts(self):
		self.assertIn("exactly 1", self.run_pf(post(assets=[]))[1])
		self.assertIn("2 to 20", self.run_pf(post(post_type="Carousel", assets=[asset()]))[1])
		ok, rep = self.run_pf(post(post_type="Image", assets=[asset(), asset()]))
		self.assertIn("exactly 1", rep)

	def test_story_takes_1_to_20_frames(self):
		jpg = lambda i: asset(f"https://c/{i}.jpg", "IMAGE")  # noqa: E731
		for n in (1, 2, 3, 20):
			rep = self.run_pf(post(post_type="Story", assets=[jpg(i) for i in range(n)]))[1]
			self.assertNotIn("A story needs", rep, n)
		self.assertIn("A story needs 1 to 20 files; there are 0", self.run_pf(post(post_type="Story", assets=[]))[1])
		self.assertIn("A story needs 1 to 20 files; there are 21", self.run_pf(post(post_type="Story", assets=[jpg(i) for i in range(21)]))[1])

	def test_reel_needs_video(self):
		ok, rep = self.run_pf(post(assets=[asset("https://c/a.jpg", "IMAGE")]))
		self.assertIn("needs a video", rep)

	def test_http_url_rejected(self):
		ok, rep = self.run_pf(post(assets=[asset("http://c/a.mp4")]))
		self.assertFalse(ok)
		self.assertIn("not https", rep)

	def test_unreachable_never_raises(self):
		bad = {"ok": False, "status": None, "content_type": "", "size": None, "error": "ConnectionError: boom"}
		d = post(assets=[asset()])
		ok, rep = self.run_pf(d, url=bad)
		self.assertFalse(ok)
		self.assertIn("Meta could not open this link", rep)
		self.assertIn("Must fix", d.assets[0].check_note)

	def test_probe_exception_becomes_line(self):
		with patch.object(preflight.frappe, "get_cached_doc", create=True, return_value=settings()), \
			patch.object(preflight.media_probe, "check_url", side_effect=OSError("x")):
			ok, rep = preflight.run_preflight(post(assets=[asset()]))
		self.assertFalse(ok)
		self.assertIn("Meta could not open this link", rep)

	def test_wrong_content_type(self):
		ok, rep = self.run_pf(post(assets=[asset()]), url=dict(OK_URL, content_type="text/html"))
		self.assertIn("not a video", rep)


class TestReelRules(Base):
	def go(self, **info):
		d = post(assets=[asset()])
		ok, rep = self.run_pf(d, video=good_video_info(**info))
		return ok, rep, d

	def test_fills_row_fields(self):
		ok, rep, d = self.go()
		a = d.assets[0]
		self.assertEqual((a.width, a.height, a.duration_s, a.codec, a.size_bytes), (1080, 1920, 20.0, "avc1", 20_000_000))
		self.assertEqual(a.check_note, "OK")

	def test_duration_bounds(self):
		self.assertFalse(self.go(duration_s=2.0)[0])
		self.assertFalse(self.go(duration_s=16 * 60)[0])
		self.assertTrue(self.go(duration_s=15 * 60)[0])

	def test_ratio_916_within_one_percent(self):
		self.assertTrue(self.go(width=1080, height=1920)[0])
		self.assertTrue(self.go(width=1080, height=1915)[0])
		self.assertFalse(self.go(width=1080, height=1350)[0])

	def test_size_cap(self):
		self.assertFalse(self.go(size_bytes=301 * 1024 * 1024)[0])

	def test_codec(self):
		self.assertFalse(self.go(codec="vp09")[0])
		self.assertTrue(self.go(codec="hvc1")[0])

	def test_hdr_is_error_with_fix(self):
		ok, rep, _ = self.go(hdr="HLG", codec="hvc1")
		self.assertFalse(ok)
		self.assertIn("turn off HDR on the phone", rep)

	def test_vfr_is_warning(self):
		ok, rep, _ = self.go(vfr=True)
		self.assertTrue(ok)
		self.assertIn("constant frame rate", rep)
		self.assertIn("### Check", rep)

	def test_moov_at_end_and_fps_are_warnings(self):
		ok, rep, _ = self.go(moov_at_end=True, fps=15.0)
		self.assertTrue(ok)
		self.assertIn("fast start", rep)
		self.assertIn("15 fps", rep)

	def test_unreadable_video(self):
		ok, rep, _ = self.go(ok=False, error="no moov")
		self.assertFalse(ok)
		self.assertIn("no moov", rep)


class TestImages(Base):
	def make(self, fmt="PNG", size=(1080, 1080), mode="RGB", color=(200, 10, 10)):
		from PIL import Image

		buf = io.BytesIO()
		Image.new(mode, size, color if mode == "RGB" else (*color, 128)).save(buf, fmt)
		return buf.getvalue()

	def run_img(self, data, post_type="Image", url="https://c/pic.png", **kw):
		d = post(post_type=post_type, assets=[asset(url, "IMAGE")], **kw)
		saved = {}

		def fake_get_doc(spec):
			saved.update(spec)
			m = MagicMock()
			m.file_url = "/files/" + spec["file_name"]
			return m

		with patch.object(preflight.frappe, "get_cached_doc", create=True, return_value=settings()), \
			patch.object(preflight.frappe, "get_doc", create=True, side_effect=fake_get_doc), \
			patch.object(preflight.media_probe, "check_url", return_value=dict(OK_URL, content_type="image/png")), \
			patch.object(preflight.frappe.utils, "get_url", side_effect=lambda p="": "https://site.test" + p), \
			patch.object(preflight.frappe.utils, "get_url", side_effect=lambda p="": "https://site.test" + p), 			patch.object(preflight, "_download_image", return_value=data):
			res = preflight.run_preflight(d)
		return res, d, saved

	def test_png_converted_to_jpeg_and_url_swapped(self):
		(ok, rep), d, saved = self.run_img(self.make("PNG"))
		self.assertTrue(ok, rep)
		a = d.assets[0]
		self.assertEqual(a.original_url, "https://c/pic.png")
		self.assertTrue(a.url.startswith("https://site.test/files/pic-"))
		self.assertTrue(a.url.endswith(".jpg"))
		self.assertEqual(saved["is_private"], 0)
		self.assertEqual(saved["content"][:2], b"\xff\xd8")
		self.assertEqual((a.width, a.height, a.codec), (1080, 1080, "JPEG"))
		self.assertIn("converted to JPEG", rep)

	def test_rgba_webp_converts(self):
		(ok, rep), d, saved = self.run_img(self.make("WEBP", mode="RGBA"), url="https://c/x.webp")
		self.assertTrue(ok, rep)
		self.assertEqual(saved["content"][:2], b"\xff\xd8")

	def test_jpeg_left_alone(self):
		(ok, rep), d, saved = self.run_img(self.make("JPEG"), url="https://c/pic.jpg")
		self.assertTrue(ok, rep)
		self.assertEqual(d.assets[0].url, "https://c/pic.jpg")
		self.assertEqual(d.assets[0].original_url, "")
		self.assertEqual(saved, {})

	def test_feed_ratio_limits(self):
		self.assertTrue(self.run_img(self.make("JPEG", (1080, 1350)))[0][0])  # 4:5
		self.assertTrue(self.run_img(self.make("JPEG", (1910, 1000)))[0][0])  # 1.91:1
		(ok, rep), *_ = self.run_img(self.make("JPEG", (1080, 1920)))  # 9:16 in feed
		self.assertFalse(ok)
		self.assertIn("4:5", rep)
		(ok, rep), *_ = self.run_img(self.make("JPEG", (2000, 900)))
		self.assertFalse(ok)

	def test_story_image_ratio_is_warning(self):
		(ok, rep), *_ = self.run_img(self.make("JPEG", (1080, 1080)), post_type="Story")
		self.assertTrue(ok)
		self.assertIn("not 9:16", rep)

	def test_unreadable_image(self):
		(ok, rep), *_ = self.run_img(b"not an image")
		self.assertFalse(ok)
		self.assertIn("cannot be read", rep)

	def test_conversion_failure_is_reported(self):
		d = post(post_type="Image", assets=[asset("https://c/pic.png", "IMAGE")])
		with patch.object(preflight.frappe, "get_cached_doc", create=True, return_value=settings()), \
			patch.object(preflight.frappe, "get_doc", create=True, side_effect=RuntimeError("disk")), \
			patch.object(preflight.media_probe, "check_url", return_value=dict(OK_URL, content_type="image/png")), \
			patch.object(preflight, "_download_image", return_value=self.make("PNG")):
			ok, rep = preflight.run_preflight(d)
		self.assertFalse(ok)
		self.assertIn("conversion failed", rep)

	def test_carousel_note(self):
		d = post(post_type="Carousel", assets=[asset("https://c/1.jpg", "IMAGE"), asset("https://c/2.jpg", "IMAGE")])
		with patch.object(preflight.frappe, "get_cached_doc", create=True, return_value=settings()), \
			patch.object(preflight.media_probe, "check_url", return_value=dict(OK_URL, content_type="image/jpeg")), \
			patch.object(preflight, "_download_image", return_value=self.make("JPEG")):
			ok, rep = preflight.run_preflight(d)
		self.assertTrue(ok, rep)
		self.assertIn("crops every slide", rep)


class TestEndToEndProbe(Base):
	"""Real media_probe parser feeding preflight (synthetic MP4, fake HTTP)."""

	def test_hdr_mp4_blocks(self):
		blob = tm.mp4(tm.moov(tm.trak(fourcc=b"hvc1", transfer=18), duration=20000))
		d = post(assets=[asset()])
		with patch.object(preflight.frappe, "get_cached_doc", create=True, return_value=settings()), \
			patch.object(preflight.media_probe, "check_url", return_value=OK_URL), \
			patch.object(media_probe, "http_fetch", tm.fake_fetch_for(blob)):
			ok, rep = preflight.run_preflight(d)
		self.assertFalse(ok)
		self.assertIn("HDR", rep)
		self.assertEqual(d.assets[0].codec, "hvc1")


if __name__ == "__main__":
	unittest.main()
