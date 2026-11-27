"""TikTok photo drafts: window, conversion, pending mark, by-hand fallback, guards. No network, no site."""

import io
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe  # noqa: E402
import requests  # noqa: E402
from PIL import Image  # noqa: E402

from jarz_social.services import tiktok, tiktok_photo as tp  # noqa: E402
from jarz_social.services.studio import post_rules, words  # noqa: E402
from jarz_social.services.studio.publish import checks, resume, tell  # noqa: E402

SLOT = datetime(2026, 11, 28, 12, 0, 0)
CDN = "https://cdn.test"
PREFIX = "https://cdn.test/review/"
SRC = "https://cdn.test/review/abc/p1.jpg"


def png_bytes(w=200, h=300, alpha=False):
	buf = io.BytesIO()
	Image.new("RGBA" if alpha else "RGB", (w, h), (200, 30, 60, 128) if alpha else (200, 30, 60)).save(buf, "PNG")
	return buf.getvalue()


def jpg_bytes(w=200, h=300):
	buf = io.BytesIO()
	Image.new("RGB", (w, h), (10, 120, 200)).save(buf, "JPEG", quality=90)
	return buf.getvalue()


def size_of(data):
	return Image.open(io.BytesIO(data)).size


def settings(**kw):
	vals = {"tiktok_enabled": 1, "tiktok_business_id": "biz-1", "tiktok_refresh_token": "RT"}
	vals.update(kw)
	s = MagicMock()
	s.get.side_effect = lambda k, d=None: vals.get(k, d)
	s.get_password.side_effect = lambda k, raise_exception=True: "x" if k in ("tiktok_refresh_token", "tiktok_access_token") else None
	return s


class World:
	"""One Social Post, its Publish Log and every outside call, all faked."""

	def __init__(self, urls=(SRC,), caption="A caption\nsecond line", slot=SLOT, **extra):
		self.fields = {
			"status": "Scheduled", "post_to_tiktok": 1, "tiktok_status": "By hand", "tiktok_error": "", "tiktok_publish_id": "",
			"slot_time": slot, "caption": caption, "studio_piece": "PC-1", "assignee": None,
			"approved_by": "founder", "content_hash": "h1", "approval_hash": "h1",
		}
		self.fields.update(extra)
		self.assets = [SimpleNamespace(idx=i + 1, url=u, media_type="IMAGE") for i, u in enumerate(urls)]
		self.logs = []
		self.requests = []
		self.sets = []
		self.notified = []
		self.uploads = []
		self.files = {}
		self.request_effect = None
		self.other_piece_post_with_draft = False
		self.prefixes = [PREFIX]
		self.settings = settings()
		self.check_problems = []
		self.world_doc = self._doc()

	def _doc(world):
		class Doc:
			name = "SP-1"

			def get(self, k, d=None):
				return world.fields.get(k, d)

			def __getattr__(self, k):
				if k == "assets":
					return world.assets
				return world.fields.get(k)

			def db_set(self, k, v):
				world.fields[k] = v
				world.sets.append({k: v})

		return Doc()

	# -- the faked calls
	def get_value(self, doctype, name, fields=None, as_dict=False, **kw):
		if as_dict:
			return {f: self.fields.get(f) for f in fields}
		return self.fields.get(fields)

	def set_value(self, doctype, name, fields, **kw):
		self.fields.update(fields)
		self.sets.append(dict(fields))

	def exists(self, doctype, filters):
		return self.other_piece_post_with_draft

	def write_log(self, post, channel, step, ok, **kw):
		self.logs.append((step, bool(ok)))

	def tlog(self, post, step, path, payload, response, ok, error_code="", duration_ms=0):
		self.logs.append((step, bool(ok)))

	def pending(self, name):
		return sum(1 for s, _ in self.logs if s == "photo_pending") - sum(1 for s, _ in self.logs if s == "photo_pending_cleared")

	def attempts(self, name):
		return sum(1 for s, ok in self.logs if s in ("photo_draft", "photo_prepare") and not ok)

	def api(self, method, path, token=None, body=None, params=None):
		self.requests.append({"path": path, "body": body, "pending_at_call": self.pending("SP-1")})
		if self.request_effect:
			raise self.request_effect
		return {"code": 0, "data": {"share_id": "pub-1"}}

	def download(self, url):
		return self.files[url]

	def run(self, now=SLOT, **patch_kw):
		pats = [
			patch.object(frappe, "db", MagicMock(get_value=self.get_value, set_value=self.set_value, exists=self.exists, commit=MagicMock())),
			patch.object(frappe, "get_doc", return_value=self.world_doc),
			patch.object(frappe, "get_single", side_effect=lambda *a: self.settings),
			patch.object(frappe, "get_cached_doc", return_value={"media_cdn_base": CDN + "/"}),
			patch.object(checks, "check_post", side_effect=lambda d: self.check_problems),
			patch.object(checks, "check_publish_action", side_effect=lambda: self.check_problems),
			patch.object(checks, "guard_publish_action"),
			patch.object(resume, "write_log", side_effect=self.write_log),
			patch.object(tiktok, "_log", side_effect=self.tlog),
			patch.object(tiktok, "pending_photo_sends", side_effect=self.pending),
			patch.object(tiktok, "photo_attempts", side_effect=self.attempts),
			patch.object(tiktok, "refresh_token_if_needed", return_value="AT"),
			patch.object(tiktok, "_request", side_effect=self.api),
			patch.object(tiktok, "posting_host_ok", return_value=True),
			patch.object(tiktok, "is_connected", return_value=True),
			patch.object(tp, "_download", side_effect=self.download),
			patch.object(tp, "verified_prefixes", side_effect=lambda: self.prefixes),
			patch.object(tp, "_grace_h", return_value=3.0),
			patch.object(tp, "_max_attempts", return_value=3),
			patch.object(tell, "tiktok_by_hand", side_effect=lambda n, why, a=None: self.notified.append(("hand", why))),
			patch.object(tell, "tiktok_draft_sent", side_effect=lambda n, a=None: self.notified.append(("draft", None))),
			patch("jarz_social.services.studio.s3.head", return_value=None),
			patch("jarz_social.services.studio.s3.put_object", side_effect=lambda k, b, c: self.uploads.append((k, b, c))),
		]
		for p in pats:
			p.start()
		try:
			return tp.process_post("SP-1", now)
		finally:
			for p in pats:
				p.stop()


def sent_world(**kw):
	w = World(**kw)
	w.files[SRC] = jpg_bytes()
	return w


class TestWindow(unittest.TestCase):
	def test_three_hours_ahead_to_three_hours_past(self):
		self.assertEqual(tp.window_state(SLOT, SLOT - timedelta(hours=3, minutes=1)), "early")
		self.assertEqual(tp.window_state(SLOT, SLOT - timedelta(hours=3)), "send")
		self.assertEqual(tp.window_state(SLOT, SLOT), "send")
		self.assertEqual(tp.window_state(SLOT, SLOT + timedelta(hours=3)), "send")
		self.assertEqual(tp.window_state(SLOT, SLOT + timedelta(hours=3, minutes=1)), "missed")

	def test_sent_three_hours_before_slot(self):
		w = sent_world()
		self.assertEqual(w.run(SLOT - timedelta(hours=3)), "sent")
		self.assertEqual(len(w.requests), 1)

	def test_early_and_missed_send_nothing(self):
		for now, want in ((SLOT - timedelta(hours=3, minutes=1), "early"), (SLOT + timedelta(hours=3, minutes=1), "missed")):
			w = sent_world()
			self.assertEqual(w.run(now), want)
			self.assertEqual(w.requests, [])
			self.assertEqual(w.fields["tiktok_status"], "By hand")

	def test_sent_three_hours_after_slot(self):
		w = sent_world()
		self.assertEqual(w.run(SLOT + timedelta(hours=3)), "sent")


class TestDraftBody(unittest.TestCase):
	def test_draft_request_and_status(self):
		w = sent_world(caption="x" * 200 + "\nsecond")
		self.assertEqual(w.run(), "sent")
		req = w.requests[0]
		self.assertEqual(req["path"], "/business/photo/publish/")
		body = req["body"]
		self.assertIs(body["post_info"]["is_draft"], True)
		self.assertEqual(body["post_info"]["privacy_level"], "SELF_ONLY")
		self.assertEqual(body["photo_images"], [SRC])
		self.assertEqual(body["photo_cover_index"], 0)
		self.assertEqual(body["business_id"], "biz-1")
		self.assertEqual(len(body["post_info"]["title"]), 90)
		self.assertEqual(w.fields["tiktok_status"], "Draft sent")
		self.assertEqual(w.fields["tiktok_publish_id"], "pub-1")
		self.assertEqual(w.notified, [("draft", None)])

	def test_status_words(self):
		self.assertEqual(words.say("tiktok.draft_sent", "en"), "Sent to your TikTok drafts — add a sound and post")
		self.assertIn("drafts", words.say("tiktok.draft_sent", "ar"))
		self.assertIn("sound", words.say("tiktok.draft_sent", "ar"))


class TestConversion(unittest.TestCase):
	def test_png_becomes_jpg_under_the_cdn_prefix(self):
		w = World(urls=("https://cdn.test/review/abc/p1.png",))
		w.files["https://cdn.test/review/abc/p1.png"] = png_bytes(400, 600, alpha=True)
		self.assertEqual(w.run(), "sent")
		sent = w.requests[0]["body"]["photo_images"][0]
		self.assertTrue(sent.startswith(CDN + "/review/tiktok-photo/") and sent.endswith(".jpg"))
		self.assertEqual(len(w.uploads), 1)
		key, data, ctype = w.uploads[0]
		self.assertEqual(sent, CDN + "/" + key)
		self.assertEqual(ctype, "image/jpeg")
		self.assertEqual(Image.open(io.BytesIO(data)).format, "JPEG")

	def test_oversize_is_shrunk_same_aspect(self):
		url = "https://cdn.test/review/abc/big.jpg"
		w = World(urls=(url,))
		w.files[url] = jpg_bytes(2160, 3840)
		self.assertEqual(w.run(), "sent")
		self.assertEqual(size_of(w.uploads[0][1]), (1080, 1920))

	def test_landscape_limit_and_odd_aspect(self):
		self.assertEqual(tp.target_size(4000, 2000), (1920, 960))
		self.assertEqual(tp.target_size(3000, 4000), (1080, 1440))
		self.assertEqual(tp.target_size(1080, 1920), (1080, 1920))

	def test_fitting_jpg_is_sent_as_is(self):
		w = sent_world()
		self.assertEqual(w.run(), "sent")
		self.assertEqual(w.uploads, [])
		self.assertEqual(w.requests[0]["body"]["photo_images"], [SRC])

	def test_heavy_file_needs_conversion(self):
		self.assertTrue(tp.needs_conversion(SRC, "JPEG", 1000, 1500, 21 * 1024 * 1024))
		self.assertFalse(tp.needs_conversion(SRC, "JPEG", 1000, 1500, 5 * 1024 * 1024))
		self.assertTrue(tp.needs_conversion("https://x/p.png", "PNG", 100, 100, 10))

	def test_to_jpeg_flattens_alpha(self):
		out = Image.open(io.BytesIO(tp.to_jpeg(png_bytes(100, 100, alpha=True))))
		self.assertEqual((out.format, out.mode), ("JPEG", "RGB"))


class TestPendingBeforeCall(unittest.TestCase):
	def test_pending_mark_exists_when_the_request_goes_out(self):
		w = sent_world()
		w.run()
		self.assertEqual(w.requests[0]["pending_at_call"], 1)

	def test_timeout_keeps_pending_and_a_retry_never_sends_again(self):
		w = sent_world()
		w.request_effect = requests.Timeout("slow")
		self.assertEqual(w.run(), "by_hand")
		self.assertEqual(len(w.requests), 1)
		self.assertEqual(w.pending("SP-1"), 1)
		self.assertEqual(w.fields["tiktok_status"], "By hand")
		self.assertIn("never confirmed", w.fields["tiktok_error"])
		w.request_effect = None
		self.assertEqual(w.run(SLOT + timedelta(minutes=5)), "by_hand")
		self.assertEqual(len(w.requests), 1)  # no double send

	def test_already_has_publish_id_is_never_sent(self):
		w = sent_world(tiktok_publish_id="old")
		self.assertEqual(w.run(), "skipped")
		self.assertEqual(w.requests, [])


class TestFallbackByHand(unittest.TestCase):
	def test_refused_by_tiktok_goes_by_hand_with_reason(self):
		w = sent_world()
		w.request_effect = tiktok.TikTokError("TikTok refused the request (parameters).", code=40002, http_status=200)
		self.assertEqual(w.run(), "by_hand")
		self.assertEqual(w.fields["tiktok_status"], "By hand")
		self.assertIn("refused", w.fields["tiktok_error"])
		self.assertEqual(w.pending("SP-1"), 0)  # TikTok answered: nothing was made
		kind, why = w.notified[0]
		self.assertEqual(kind, "hand")
		self.assertIn("TikTok photo goes by hand", words.render(words.line("tiktok.by_hand", why=why), "en"))
		self.assertIn("هتتنشر", words.render(words.line("tiktok.by_hand", why=why), "ar"))

	def test_reason_is_not_repeated(self):
		w = sent_world()
		w.request_effect = tiktok.TikTokError("no", code=40002, http_status=200)
		w.run()
		w.run(SLOT + timedelta(minutes=5))
		self.assertEqual(len(w.notified), 1)

	def test_unverified_prefix_stays_by_hand_and_sends_nothing(self):
		w = sent_world()
		w.prefixes = ["https://other.example/"]
		self.assertEqual(w.run(), "by_hand")
		self.assertEqual(w.requests, [])
		self.assertIn("verified", w.fields["tiktok_error"])

	def test_no_verified_prefix_at_all_is_not_guessed(self):
		w = sent_world()
		w.prefixes = []
		self.assertEqual(w.run(), "by_hand")
		self.assertEqual(w.requests, [])
		self.assertEqual(w.uploads, [])

	def test_converted_file_outside_a_verified_prefix_stays_by_hand(self):
		url = "https://cdn.test/review/abc/p1.png"
		w = World(urls=(url,))
		w.files[url] = png_bytes()
		w.prefixes = ["https://cdn.test/review/abc/"]  # the original is covered, the converted folder is not
		self.assertEqual(w.run(), "by_hand")
		self.assertEqual(w.requests, [])
		self.assertEqual(w.uploads, [])

	def test_bad_format_and_limits(self):
		w = sent_world(urls=("https://cdn.test/review/abc/p1.gif",))
		self.assertEqual(w.run(), "by_hand")
		self.assertIn("JPG", w.fields["tiktok_error"])
		w = sent_world(urls=tuple("https://cdn.test/review/a/%d.jpg" % i for i in range(36)))
		self.assertEqual(w.run(), "by_hand")
		self.assertIn("35", w.fields["tiktok_error"])
		w = sent_world(caption="x" * 4001)
		self.assertEqual(w.run(), "by_hand")
		self.assertIn("4,000", w.fields["tiktok_error"])

	def test_unreadable_image_goes_by_hand(self):
		w = World()
		w.files[SRC] = b"not an image"
		self.assertEqual(w.run(), "by_hand")
		self.assertEqual(w.requests, [])

	def test_transient_error_retries_then_gives_up_by_hand(self):
		w = sent_world()
		w.request_effect = tiktok.TikTokError("TikTok HTTP 503", http_status=503)
		self.assertEqual(w.run(), "retry")
		self.assertEqual(w.fields["tiktok_status"], "By hand")
		self.assertEqual(w.fields["tiktok_error"], "")
		self.assertEqual(w.run(SLOT + timedelta(minutes=5)), "retry")
		self.assertEqual(w.run(SLOT + timedelta(minutes=10)), "by_hand")  # third failure = the cap
		self.assertIn("several tries", w.fields["tiktok_error"])
		self.assertEqual(w.pending("SP-1"), 0)
		self.assertEqual(len(w.requests), 3)
		self.assertEqual(w.run(SLOT + timedelta(minutes=15)), "skipped")  # given up: no 4th send
		self.assertEqual(len(w.requests), 3)

	def test_storage_failure_is_retried_then_by_hand(self):
		w = World(urls=("https://cdn.test/review/abc/p1.png",))
		w.files["https://cdn.test/review/abc/p1.png"] = png_bytes()
		with patch.object(tp, "store_uploads", side_effect=RuntimeError("s3 down")):
			self.assertEqual(w.run(), "retry")
			self.assertEqual(w.run(), "retry")
			self.assertEqual(w.run(), "by_hand")
		self.assertEqual(w.requests, [])

	def test_failed_draft_status_goes_back_by_hand(self):
		w = sent_world()
		w.run()
		self.assertEqual(w.fields["tiktok_status"], "Draft sent")
		with patch.object(frappe, "db", MagicMock(get_value=w.get_value, set_value=w.set_value, commit=MagicMock())), \
			patch.object(tell, "tiktok_by_hand"):
			tp.on_draft_failed("SP-1", "picture_size_check_failed")
		self.assertEqual(w.fields["tiktok_status"], "By hand")
		self.assertIn("picture_size_check_failed", w.fields["tiktok_error"])
		self.assertEqual(w.fields["tiktok_publish_id"], "pub-1")  # never sent again


class TestGuards(unittest.TestCase):
	def test_staging_host_never_posts(self):
		with patch.object(checks, "kill_switch_on", return_value=True), patch.object(tiktok, "posting_host_ok", return_value=False), \
			patch.object(frappe, "get_all") as q:
			self.assertEqual(tp.send_due(), {"skipped": "not the posting host"})
		q.assert_not_called()

	def test_kill_switch_off_does_nothing(self):
		with patch.object(checks, "kill_switch_on", return_value=False), patch.object(frappe, "get_all") as q:
			self.assertEqual(tp.send_due(), {"skipped": "kill switch off"})
		q.assert_not_called()

	def test_failed_pre_post_check_blocks(self):
		w = sent_world()
		w.check_problems = [{"code": "wrong_host", "message": "x"}]
		self.assertEqual(w.run(), "blocked")
		self.assertEqual(w.requests, [])

	def test_the_request_function_refuses_on_its_own(self):
		with patch.object(checks, "check_publish_action", return_value=[{"code": "wrong_host", "message": "no"}]), \
			patch.object(tiktok, "_request") as rq:
			with self.assertRaises(tiktok.TikTokError):
				tiktok._post_photo_publish("AT", {})
		rq.assert_not_called()

	def test_tiktok_off_sends_nothing(self):
		w = sent_world()
		w.settings = settings(tiktok_enabled=0)
		self.assertEqual(w.run(), "skipped")
		self.assertEqual(w.requests, [])

	def test_not_approved_never_sends(self):
		w = sent_world(approved_by="")
		self.assertEqual(w.run(), "blocked")
		w = sent_world(content_hash="h2")
		self.assertEqual(w.run(), "blocked")
		self.assertEqual(w.requests, [])

	def test_not_scheduled_never_sends(self):
		w = sent_world(status="Draft")
		self.assertEqual(w.run(), "blocked")
		self.assertEqual(w.requests, [])

	def test_approval_hash_fields_are_never_touched(self):
		from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic

		w = sent_world()
		w.run()
		touched = {k for s in w.sets for k in s}
		self.assertTrue(touched <= {"tiktok_status", "tiktok_error", "tiktok_publish_id"}, touched)
		self.assertFalse(touched & set(logic.HASH_FIELDS))
		self.assertFalse({"approval_hash", "content_hash", "approved_by"} & touched)
		self.assertFalse({"tiktok_status", "tiktok_error", "tiktok_publish_id", "post_to_tiktok"} & set(logic.HASH_FIELDS))


class TestOncePerPiece(unittest.TestCase):
	def test_post_without_the_tiktok_part_is_skipped(self):
		w = sent_world(post_to_tiktok=0)
		self.assertEqual(w.run(), "skipped")
		self.assertEqual(w.requests, [])

	def test_piece_that_already_has_a_draft_is_skipped(self):
		w = sent_world()
		w.other_piece_post_with_draft = True
		self.assertEqual(w.run(), "skipped")
		self.assertEqual(w.requests, [])

	def test_part_rule_unchanged(self):
		self.assertEqual(post_rules.tiktok_part_wanted("Feed static", False), 1)
		self.assertEqual(post_rules.tiktok_part_wanted("Feed static", True), 0)
		self.assertEqual(post_rules.tiktok_part_wanted("Story", False), 0)
		self.assertEqual(post_rules.tiktok_status_for("Feed carousel", 1, ""), "By hand")
		self.assertEqual(post_rules.tiktok_status_for("Feed carousel", 1, "Draft sent"), "Draft sent")

	def test_draft_sent_reads_as_by_hand_on_the_card(self):
		row = {"post_to_tiktok": 1, "tiktok_status": "Draft sent", "tiktok_publish_id": "pub-1", "status": "Scheduled"}
		self.assertEqual(post_rules.platform_status(row)["TikTok"], "by hand")

	def test_reels_are_not_photos(self):
		w = sent_world()
		w.assets = [SimpleNamespace(idx=1, url="https://cdn.test/v.mp4", media_type="VIDEO")]
		self.assertEqual(w.run(), "not_photo")
		self.assertEqual(w.requests, [])


class TestVerifiedPrefixConfig(unittest.TestCase):
	def test_list_or_comma_text(self):
		with patch.object(tp.publish_config, "conf_value", return_value="https://a.test/x/, https://b.test/y/\nhttp://insecure/"):
			self.assertEqual(tp.verified_prefixes(), ["https://a.test/x/", "https://b.test/y/"])
		with patch.object(tp.publish_config, "conf_value", return_value=None):
			self.assertEqual(tp.verified_prefixes(), [])

	def test_prefix_match(self):
		self.assertTrue(tp.is_verified("https://cdn.test/review/a.jpg", ["https://cdn.test/review/"]))
		self.assertFalse(tp.is_verified("https://cdn.test/other/a.jpg", ["https://cdn.test/review/"]))
		self.assertFalse(tp.is_verified("https://cdn.test/review/a.jpg", []))


if __name__ == "__main__":
	unittest.main()
