"""The ``media`` endpoint group: uploads straight to S3 (S3 itself is faked, never the network)."""

from __future__ import annotations

import unittest
from datetime import datetime
from unittest import mock

from jarz_social.api.studio import media as api
from jarz_social.api.studio import share
from jarz_social.services.studio import media_api, s3
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

FOUNDER, LEAD, CREATOR, STORY, SERVICE, UPLOADER = (
	"Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Service", "Studio Uploader",
)  # fmt: skip
MIB = 1024 * 1024
CDN = "https://cdn.example.test"
SHA = "ab" * 32


class FakeS3:
	"""Stands in for ``services/studio/s3.py``: records calls, answers like S3 would."""

	S3Error = s3.S3Error
	S3ConfigError = s3.S3ConfigError

	def __init__(self):
		self.objects: dict[str, int] = {}
		self.bodies: dict[str, tuple[bytes, str]] = {}
		self.calls: list[tuple] = []
		self.config_error = None
		self.complete_error = None

	def ensure_configured(self):
		if self.config_error:
			raise self.config_error

	def presign_put(self, key, content_type, expires):
		self.calls.append(("presign_put", key, content_type, expires))
		return {"method": "PUT", "url": f"https://s3.example.test/{key}?sig=X", "headers": {"Content-Type": content_type}}

	def create_multipart(self, key, content_type):
		self.calls.append(("create_multipart", key))
		return "S3UP1"

	def presign_part(self, key, s3_upload_id, part_no, expires):
		return f"https://s3.example.test/{key}?partNumber={part_no}&uploadId={s3_upload_id}&sig=X"

	def complete_multipart(self, key, s3_upload_id, parts):
		self.calls.append(("complete_multipart", key, s3_upload_id, parts))
		if self.complete_error:
			raise s3.S3Error(self.complete_error)

	def abort_multipart(self, key, s3_upload_id):
		self.calls.append(("abort_multipart", key, s3_upload_id))

	def head(self, key):
		self.calls.append(("head", key))
		return {"bytes": self.objects[key], "content_type": "x"} if key in self.objects else None

	def delete(self, key):
		self.calls.append(("delete", key))
		self.objects.pop(key, None)

	def presign_get(self, key, expires, disposition=None):
		self.calls.append(("presign_get", key, expires, disposition))
		return f"https://s3.example.test/{key}?sig=X"

	def get_object(self, key, max_bytes):
		self.calls.append(("get_object", key, max_bytes))
		self.ensure_configured()
		if key not in self.bodies:
			raise s3.S3Error("NoSuchKey")
		body, ctype = self.bodies[key]
		if len(body) > max_bytes:
			raise s3.S3Error("TooLarge")
		return {"body": body, "content_type": ctype}

	def named(self, name):
		return [c for c in self.calls if c[0] == name]


class Base(unittest.TestCase):
	size = 2 * MIB

	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("reem@example.test", [STORY])
		self.s3 = FakeS3()
		for patcher in (
			mock.patch.object(media_api, "s3", self.s3),
			mock.patch.object(media_api, "get_settings", lambda: {"media_cdn_base": CDN, "media_bucket": "jarz-media"}),
			mock.patch.object(media_api, "_now", lambda: datetime(2026, 11, 25, 14, 5, 0)),
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		self._n = 0

	def rid(self):
		self._n += 1
		return f"req-{self._n}"

	def assertFails(self, code, status, field=None):
		self.assertEqual(self.site.response.get("http_status_code"), status)
		assert_error_envelope(self.site.error, code)
		if field:
			self.assertEqual(self.site.error["error"]["field"], field)

	def begin(self, size=2 * MIB, ct="image/jpeg", name="photo.jpg", purpose="asset", **kw):
		self.site.response.clear()
		return api.begin_upload(filename=name, content_type=ct, bytes=size, purpose=purpose, request_id=self.rid(), **kw)

	def stored(self, size=None):
		"""Put the announced object into the fake bucket (what the client's PUT would do)."""
		key = next(c[1] for c in self.s3.calls if c[0] in ("presign_put", "create_multipart"))
		self.s3.objects[key] = size if size is not None else self.size

	def finish(self, begun, stored=None, **kw):
		self.stored(stored)
		return api.complete_upload(upload_id=begun["upload_id"], request_id=self.rid(), **kw)


class TestBeginUpload(Base):
	def test_small_file_is_one_presigned_put(self):
		out = self.begin()
		assert_matches_shape(out, "media.begin_upload")
		self.assertEqual(out["mode"], "single")
		self.assertEqual(out["media_kind"], "image")
		self.assertEqual(out["put"]["headers"], {"Content-Type": "image/jpeg"})
		self.assertEqual(out["parts"], [])
		self.assertIsNone(out["part_size"])
		self.assertEqual(out["expires_at"], "2026-11-25T16:05:00+02:00")
		self.assertRegex(out["upload_id"], r"^UPL-[0-9a-f]{10}$")
		key = self.s3.named("presign_put")[0][1]
		self.assertRegex(key, r"^review/2026-11-25-asset-[0-9a-f]{12}/photo\.jpg$")

	def test_sixteen_mb_is_single_and_one_byte_more_is_multipart(self):
		self.assertEqual(self.begin(size=16 * MIB)["mode"], "single")
		self.assertEqual(self.begin(size=16 * MIB + 1, ct="video/mp4", name="a.mp4")["mode"], "multipart")

	def test_big_file_is_multipart_with_8mib_parts(self):
		out = self.begin(size=20 * MIB, ct="video/mp4", name="clip.mp4", purpose="version_file")
		assert_matches_shape(out, "media.begin_upload")
		self.assertEqual(out["media_kind"], "video")
		self.assertEqual(out["part_size"], 8 * MIB)
		self.assertEqual([p["part_no"] for p in out["parts"]], [1, 2, 3])
		self.assertEqual([p["size"] for p in out["parts"]], [8 * MIB, 8 * MIB, 4 * MIB])
		self.assertIsNone(out["put"])
		self.assertIn("review/2026-11-25-version-file-", out["parts"][0]["url"])

	def test_file_name_is_made_safe_and_keeps_an_extension(self):
		self.begin(name="../my photo (1).JPG")
		self.assertTrue(self.s3.named("presign_put")[0][1].endswith("/my_photo_1.jpg"))
		self.begin(name="صورة", ct="image/png")
		self.assertTrue(self.s3.named("presign_put")[1][1].endswith("/file.png"))

	def test_every_people_role_and_the_uploader_may_begin(self):
		for role in (FOUNDER, LEAD, CREATOR, STORY, UPLOADER):
			self.site.login("u@example.test", [role])
			self.assertIsNotNone(self.begin(), role)

	def test_the_bot_may_begin_and_outsiders_are_refused(self):
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNotNone(self.begin())
		for roles in (["Studio Moderator"], []):
			self.site.login("u@example.test", roles)
			self.assertIsNone(self.begin())
			self.assertFails("NOT_PERMITTED", 403)

	def test_shadow_refused(self):
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.begin())
		self.assertFails("SHADOW_MODE", 423)
		self.assertEqual(self.s3.calls, [])

	def test_validation_errors_name_their_field(self):
		cases = [
			(dict(purpose="avatar"), "purpose"),
			(dict(ct="application/pdf", name="a.pdf"), "content_type"),
			(dict(ct="video/mp4", name="a.mp4", purpose="consent_proof"), "content_type"),
			(dict(ct="video/mp4", name="a.mp4", purpose="reference_image"), "content_type"),
			(dict(size=0), "bytes"),
			(dict(size=3 * 1024 * MIB), "bytes"),
			(dict(size=81 * MIB, ct="video/mp4", name="a.mp4", purpose="story_frame"), "bytes"),
			(dict(sha256="xyz"), "sha256"),
			(dict(name=""), "filename"),
		]
		for kw, field in cases:
			self.assertIsNone(self.begin(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_story_clip_limit_is_80mb_and_only_for_story_frames(self):
		self.assertIsNotNone(self.begin(size=80 * MIB, ct="video/mp4", name="a.mp4", purpose="story_frame"))
		self.assertIsNotNone(self.begin(size=300 * MIB, ct="video/mp4", name="a.mp4", purpose="version_file"))

	def test_retry_with_the_same_request_id_changes_nothing(self):
		kw = dict(filename="p.jpg", content_type="image/jpeg", bytes=MIB, purpose="asset")
		first = api.begin_upload(request_id="same", **kw)
		self.assertEqual(api.begin_upload(request_id="same", **kw), first)
		self.assertEqual(len(self.s3.named("presign_put")), 1)
		self.assertIsNone(api.begin_upload(request_id="same", **{**kw, "filename": "q.jpg"}))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_rate_limit_for_people_not_for_the_robot(self):
		with mock.patch.object(media_api, "RATE_LIMIT", 2):
			self.begin()
			self.begin()
			self.assertIsNone(self.begin())
			self.assertFails("RATE_LIMITED", 429)
			for who, role in (("colab@example.test", UPLOADER), ("bot@example.test", SERVICE)):
				self.site.login(who, [role])
				for _ in range(4):
					self.assertIsNotNone(self.begin(), who)

	def test_missing_aws_setup_is_a_server_error_that_leaks_nothing(self):
		self.s3.config_error = s3.S3ConfigError("Site config is missing studio_s3_secret_access_key.")
		self.assertIsNone(self.begin())
		self.assertFails("SERVER_ERROR", 500)
		self.assertNotIn("studio_s3", self.site.error["error"]["message"])


class TestCompleteUpload(Base):
	def test_single_creates_the_media_row(self):
		b = self.begin(sha256=SHA.upper())
		out = self.finish(b)
		assert_matches_shape(out, "media.complete_upload")
		self.assertEqual(out["kind"], "image")
		row = self.site.rows("Studio Media")[0]
		self.assertEqual(out["id"], row["name"])
		self.assertEqual(row["storage"], "s3")
		self.assertEqual(row["source"], "upload")
		self.assertEqual(row["bytes"], 2 * MIB)
		self.assertEqual(row["sha256"], SHA)
		self.assertRegex(row["s3_key"], r"^review/2026-11-25-asset-[0-9a-f]{12}/photo\.jpg$")
		self.assertEqual(row["cdn_url"], f"{CDN}/{row['s3_key']}")
		self.assertEqual(out["url"], row["cdn_url"])
		self.assertIsNone(out["thumb_url"])

	def test_sha_from_complete_is_recorded_and_must_match_begin(self):
		b = self.begin(sha256=SHA)
		self.stored()
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], sha256="cd" * 32, request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "sha256")
		self.assertEqual(self.site.rows("Studio Media"), [])
		self.assertIsNotNone(api.complete_upload(upload_id=b["upload_id"], sha256=SHA, request_id=self.rid()))
		self.assertEqual(self.site.rows("Studio Media")[0]["sha256"], SHA)

	def test_retry_replays_and_a_second_completion_is_already_done(self):
		b = self.begin()
		self.stored()
		first = api.complete_upload(upload_id=b["upload_id"], request_id="c1")
		self.assertEqual(api.complete_upload(upload_id=b["upload_id"], request_id="c1"), first)
		self.assertEqual(len(self.site.rows("Studio Media")), 1)
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id="c2"))
		self.assertFails("ALREADY_DONE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Media")
		self.assertEqual(self.site.error["error"]["current"]["id"], first["id"])

	def test_object_not_in_storage_is_refused(self):
		b = self.begin()
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "upload_id")
		self.assertEqual(self.site.rows("Studio Media"), [])

	def test_wrong_size_is_refused_and_the_object_removed(self):
		b = self.begin()
		self.assertIsNone(self.finish(b, stored=3 * MIB))
		self.assertFails("VALIDATION", 422, "upload_id")
		self.assertEqual(len(self.s3.named("delete")), 1)
		self.assertEqual(self.site.rows("Studio Media"), [])

	def test_unknown_upload_and_someone_elses_upload_are_not_found(self):
		self.assertIsNone(api.complete_upload(upload_id="UPL-nope", request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)
		b = self.begin()
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)

	def test_role_and_shadow_refusals(self):
		b = self.begin()
		self.site.login("bot@example.test", ["Studio Moderator"])
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id=self.rid()))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id=self.rid()))
		self.assertFails("SHADOW_MODE", 423)

	def test_multipart_completes_with_ordered_parts(self):
		self.size = 20 * MIB
		b = self.begin(size=20 * MIB, ct="video/mp4", name="clip.mp4", purpose="version_file")
		parts = [{"part_no": 3, "etag": '"c"'}, {"part_no": 1, "etag": '"a"'}, {"part_no": 2, "etag": '"b"'}]
		out = self.finish(b, parts=parts)
		assert_matches_shape(out, "media.complete_upload")
		self.assertEqual(out["kind"], "video")
		done = self.s3.named("complete_multipart")[0]
		self.assertEqual(done[2], "S3UP1")
		self.assertEqual([p["part_no"] for p in done[3]], [1, 2, 3])
		self.assertEqual(self.site.rows("Studio Media")[0]["bytes"], 20 * MIB)

	def test_multipart_parts_are_checked(self):
		self.size = 20 * MIB
		b = self.begin(size=20 * MIB, ct="video/mp4", name="clip.mp4", purpose="version_file")
		good = [{"part_no": i, "etag": f'"{i}"'} for i in (1, 2, 3)]
		bad_sets = [
			None,
			[],
			good[:1],
			[good[0], good[0], good[1]],
			[{"part_no": 1, "etag": ""}, good[1], good[2]],
		]
		for bad in bad_sets:
			self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], parts=bad, request_id=self.rid()), bad)
			self.assertFails("VALIDATION", 422, "parts")
		self.assertEqual(self.s3.named("complete_multipart"), [])

	def test_multipart_invalid_part_from_s3_is_a_validation_error(self):
		self.size = 20 * MIB
		b = self.begin(size=20 * MIB, ct="video/mp4", name="clip.mp4", purpose="version_file")
		self.s3.complete_error = "InvalidPart"
		parts = [{"part_no": i, "etag": f'"{i}"'} for i in (1, 2, 3)]
		self.assertIsNone(self.finish(b, parts=parts))
		self.assertFails("VALIDATION", 422, "parts")

	def test_missing_cdn_base_is_a_server_error(self):
		b = self.begin()
		self.stored()
		with mock.patch.object(media_api, "get_settings", lambda: {"media_cdn_base": ""}):
			self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id=self.rid()))
		self.assertFails("SERVER_ERROR", 500)


class TestAbortUpload(Base):
	def test_single_abort_removes_the_object_and_the_state(self):
		b = self.begin()
		out = api.abort_upload(upload_id=b["upload_id"])
		assert_matches_shape(out, "media.abort_upload")
		self.assertEqual(len(self.s3.named("delete")), 1)
		self.assertIsNone(api.abort_upload(upload_id=b["upload_id"]))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(api.complete_upload(upload_id=b["upload_id"], request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)

	def test_multipart_abort_frees_the_s3_parts(self):
		b = self.begin(size=20 * MIB, ct="video/mp4", name="clip.mp4", purpose="version_file")
		self.assertEqual(api.abort_upload(upload_id=b["upload_id"]), {"ok": True})
		self.assertEqual(self.s3.named("abort_multipart")[0][2], "S3UP1")

	def test_finished_upload_cannot_be_aborted(self):
		b = self.begin()
		self.finish(b)
		self.assertIsNone(api.abort_upload(upload_id=b["upload_id"]))
		self.assertFails("VALIDATION", 422, "upload_id")

	def test_someone_elses_upload_and_roles(self):
		b = self.begin()
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(api.abort_upload(upload_id=b["upload_id"]))
		self.assertFails("NOT_FOUND", 404)
		self.site.login("bot@example.test", ["Studio Moderator"])
		self.assertIsNone(api.abort_upload(upload_id=b["upload_id"]))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(api.abort_upload(upload_id=b["upload_id"]))
		self.assertFails("SHADOW_MODE", 423)


class TestDownloadLink(Base):
	def setUp(self):
		super().setUp()
		key = "review/2026-11-20-x-aa11/Gathering-Box.jpg"
		self.site.add("Studio Media", name="MED-000000107", kind="image", storage="s3", s3_key=key, cdn_url=f"{CDN}/{key}")
		self.site.add("Studio Media", name="MED-000000108", kind="image", storage="review_server", s3_key=None, cdn_url="https://erp.orderjarz.com/review/media/old/x.jpg")

	def test_attachment_by_default(self):
		out = api.download_link(media_id="MED-000000107")
		assert_matches_shape(out, "media.download_link")
		self.assertEqual(out["filename"], "Gathering-Box.jpg")
		self.assertEqual(out["expires_at"], "2026-11-25T14:15:00+02:00")
		call = self.s3.named("presign_get")[0]
		self.assertEqual(call[2], 600)
		self.assertEqual(call[3], 'attachment; filename="Gathering-Box.jpg"')

	def test_view_is_inline(self):
		api.download_link(media_id="MED-000000107", purpose="view")
		self.assertTrue(self.s3.named("presign_get")[0][3].startswith("inline;"))

	def test_file_still_on_the_review_server_gets_its_own_url(self):
		out = api.download_link(media_id="MED-000000108")
		assert_matches_shape(out, "media.download_link")
		self.assertEqual(out["url"], "https://erp.orderjarz.com/review/media/old/x.jpg")
		self.assertEqual(self.s3.named("presign_get"), [])

	def test_not_found_and_bad_purpose(self):
		self.assertIsNone(api.download_link(media_id="MED-nope"))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(api.download_link(media_id="MED-000000107", purpose="stream"))
		self.assertFails("VALIDATION", 422, "purpose")

	def test_roles(self):
		for role in (FOUNDER, LEAD, CREATOR, STORY, SERVICE):
			self.site.login("u@example.test", [role])
			self.assertIsNotNone(api.download_link(media_id="MED-000000107"), role)
		self.site.login("colab@example.test", [UPLOADER])
		self.assertIsNone(api.download_link(media_id="MED-000000107"))
		self.assertFails("NOT_PERMITTED", 403)

	def test_a_download_is_a_read_so_it_works_in_shadow(self):
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNotNone(api.download_link(media_id="MED-000000107"))


class TestFile(Base):
	KEY = "review/2026-11-20-x-aa11/Gathering-Box.jpg"

	def setUp(self):
		super().setUp()
		self.site.add("Studio Media", name="MED-000000107", kind="image", storage="s3", s3_key=self.KEY, cdn_url=f"{CDN}/{self.KEY}")
		self.site.add("Studio Media", name="MED-000000108", kind="image", storage="review_server", s3_key=None, cdn_url="http://erp.example.test/x.jpg")
		self.s3.bodies[self.KEY] = (b"JPEGBYTES", "image/jpeg")

	def test_the_bytes_come_back_as_an_attachment_with_the_right_name_and_type(self):
		self.assertIsNone(share.file(media_id="MED-000000107"))
		r = self.site.response
		self.assertEqual(r["type"], "download")
		self.assertEqual(r["filecontent"], b"JPEGBYTES")
		self.assertEqual(r["filename"], "Gathering-Box.jpg")
		self.assertEqual(r["content_type"], "image/jpeg")
		self.assertEqual(r["display_content_as"], "attachment")
		self.assertNotIn("error", r)

	def test_view_is_inline(self):
		share.file(media_id="MED-000000107", purpose="view")
		self.assertEqual(self.site.response["display_content_as"], "inline")

	def test_a_type_s3_does_not_know_is_taken_from_the_extension(self):
		self.s3.bodies[self.KEY] = (b"x", "binary/octet-stream")
		share.file(media_id="MED-000000107")
		self.assertEqual(self.site.response["content_type"], "image/jpeg")

	def test_not_found_bad_purpose_and_missing_object(self):
		share.file(media_id="MED-nope")
		self.assertFails("NOT_FOUND", 404)
		self.site.response.clear()
		share.file(media_id="MED-000000107", purpose="stream")
		self.assertFails("VALIDATION", 422, "purpose")
		self.site.response.clear()
		self.s3.bodies.clear()
		share.file(media_id="MED-000000107")
		self.assertFails("NOT_FOUND", 404)
		self.assertNotIn("filecontent", self.site.response)

	def test_too_big_is_a_clear_validation_error(self):
		with mock.patch.object(media_api, "MAX_FILE_BYTES", 3):
			self.s3.bodies[self.KEY] = (b"123456", "image/jpeg")
			share.file(media_id="MED-000000107")
		self.assertFails("VALIDATION", 422, "media_id")
		self.assertNotIn("filecontent", self.site.response)

	def test_a_plain_http_review_server_url_is_refused(self):
		share.file(media_id="MED-000000108")
		self.assertFails("VALIDATION", 422, "media_id")

	def _fake_get(self, answers):
		"""requests.get answering each URL from ``answers``: (status, headers, body)."""
		calls = []

		class Resp:
			def __init__(self, status, headers, body):
				self.status_code, self.headers, self._body = status, headers, body

			def iter_content(self, n):
				yield self._body

			def close(self):
				pass

		def get(url, **kw):
			calls.append(url)
			return Resp(*answers[url])

		return get, calls

	def test_an_old_review_url_redirected_to_the_cdn_is_followed(self):
		self.site.add("Studio Media", name="MED-000000109", kind="image", storage="review_server", s3_key=None,
			cdn_url="https://erp.example.test/review/media/a.jpg")  # fmt: skip
		get, calls = self._fake_get({
			"https://erp.example.test/review/media/a.jpg": (301, {"Location": f"{CDN}/review/legacy/a.jpg"}, b""),
			f"{CDN}/review/legacy/a.jpg": (200, {"Content-Type": "image/jpeg"}, b"OLD"),
		})  # fmt: skip
		with mock.patch("requests.get", get):
			share.file(media_id="MED-000000109")
		self.assertEqual(self.site.response["filecontent"], b"OLD")
		self.assertEqual(calls[-1], f"{CDN}/review/legacy/a.jpg")

	def test_a_redirect_to_another_host_is_refused(self):
		self.site.add("Studio Media", name="MED-000000110", kind="image", storage="review_server", s3_key=None,
			cdn_url="https://erp.example.test/review/media/b.jpg")  # fmt: skip
		get, _calls = self._fake_get({"https://erp.example.test/review/media/b.jpg": (302, {"Location": "https://evil.example/b.jpg"}, b"")})
		with mock.patch("requests.get", get):
			share.file(media_id="MED-000000110")
		self.assertFails("VALIDATION", 422, "media_id")

	def test_a_site_without_s3_keys_reads_the_file_by_its_cdn_url(self):
		self.s3.config_error = s3.S3ConfigError("Site config is missing studio_s3_access_key_id.")
		get, _calls = self._fake_get({f"{CDN}/{self.KEY}": (200, {"Content-Type": "image/jpeg"}, b"VIACDN")})
		with mock.patch("requests.get", get):
			share.file(media_id="MED-000000107")
		self.assertEqual(self.site.response["filecontent"], b"VIACDN")

	def test_roles_match_download_link(self):
		for role in (FOUNDER, LEAD, CREATOR, STORY, SERVICE):
			self.site.login("u@example.test", [role])
			self.site.response.clear()
			share.file(media_id="MED-000000107")
			self.assertEqual(self.site.response["type"], "download", role)
		self.site.login("colab@example.test", [UPLOADER])
		self.site.response.clear()
		share.file(media_id="MED-000000107")
		self.assertFails("NOT_PERMITTED", 403)

	def test_a_file_is_a_read_so_it_works_in_shadow(self):
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		share.file(media_id="MED-000000107")
		self.assertEqual(self.site.response["type"], "download")


class TestS3Module(unittest.TestCase):
	def test_missing_site_config_is_named_but_no_secret_is_shown(self):
		with self.assertRaises(s3.S3ConfigError) as ctx:
			s3.ensure_configured()
		self.assertIn("studio_s3_access_key_id", str(ctx.exception))


class TestRules(unittest.TestCase):
	def test_part_sizes(self):
		self.assertEqual(media_api.part_sizes(8 * MIB + 1), [8 * MIB, 1])
		self.assertEqual(media_api.part_sizes(16 * MIB + 1), [8 * MIB, 8 * MIB, 1])

	def test_story_clip_duration_rule(self):
		self.assertEqual(media_api.story_clip_errors("story_frame", "video", 60.5), [])
		self.assertTrue(media_api.story_clip_errors("story_frame", "video", 61))
		self.assertEqual(media_api.story_clip_errors("version_file", "video", 300), [])


if __name__ == "__main__":
	unittest.main()


class TestAudioUpload(Base):
	"""Sound files for the listen-back check: uploader and service only, purpose asset, small, never in the library."""

	TYPES = (
		("a.opus", "audio/ogg"), ("a.opus", "audio/opus"), ("a.wav", "audio/x-wav"), ("a.wav", "audio/wav"),
		("a.m4a", "audio/mp4"), ("a.m4a", "audio/x-m4a"), ("a.mp3", "audio/mpeg"),
	)  # fmt: skip

	def test_the_uploader_robot_sends_each_audio_type_and_the_row_is_kind_audio(self):
		self.site.login("robot@example.test", [UPLOADER])
		for name, ct in self.TYPES:
			out = self.begin(size=400_000, ct=ct, name=name)
			self.assertEqual((out["mode"], out["media_kind"]), ("single", "audio"), ct)
		self.s3.calls.clear()
		done = self.finish(self.begin(size=400_000, ct="audio/ogg", name="listen.opus"), stored=400_000)
		self.assertEqual(done["kind"], "audio")
		self.assertEqual(self.site.rows("Studio Media")[0]["kind"], "audio")

	def test_the_service_role_may_send_audio_through_the_service(self):
		self.site.login("bot@example.test", [SERVICE])
		out = media_api.begin_upload("a.opus", "audio/ogg", 1000, "asset")
		self.assertEqual(out["media_kind"], "audio")

	def test_people_roles_are_refused_audio(self):
		for role in (FOUNDER, LEAD, CREATOR, STORY):
			self.site.login("u@example.test", [role])
			self.assertIsNone(self.begin(size=1000, ct="audio/mpeg", name="a.mp3"), role)
			self.assertFails("NOT_PERMITTED", 403)

	def test_audio_is_only_for_purpose_asset_and_small(self):
		self.site.login("robot@example.test", [UPLOADER])
		self.assertIsNone(self.begin(size=1000, ct="audio/mpeg", name="a.mp3", purpose="version_file"))
		self.assertFails("VALIDATION", 422, "purpose")
		self.assertIsNone(self.begin(size=26 * MIB, ct="audio/mpeg", name="a.mp3"))
		self.assertFails("VALIDATION", 422, "bytes")
		self.assertIsNotNone(self.begin(size=25 * MIB, ct="audio/mpeg", name="a.mp3"))

	def test_audio_never_joins_the_library_a_version_or_a_reference(self):
		from jarz_social.services.studio import assets_api
		from jarz_social.services.studio.errors import StudioValidationError

		self.site.add("Studio Media", name="MED-AUD", kind="audio", storage="s3", cdn_url=f"{CDN}/x.opus")
		with self.assertRaises(StudioValidationError):
			assets_api.create("MED-AUD", "Clip")
